/** Phase 8C voice for the customer widget: push-to-talk capture, WAV encoding and playback.
 *
 * Privacy: audio is captured only between Start and Stop, kept in memory, sent once to this
 * deployment's own API (never to a browser or cloud speech service), and dropped. The
 * browser's SpeechRecognition API is deliberately NOT used: in some browsers it sends audio
 * to the vendor's servers. Nothing here sends a message: the transcript goes into the message
 * box and the customer decides. */

export const SAMPLE_RATE = 16_000;
export const MAX_SECONDS = 30;

/** Float samples (-1..1) at `rate` -> 16 kHz mono 16-bit PCM WAV, the only format the API
 * accepts. Resamples by averaging (a simple low-pass) when the device rate differs. */
export function encodeWav(chunks: Float32Array[], rate: number): Blob {
  const length = chunks.reduce((n, c) => n + c.length, 0);
  const input = new Float32Array(length);
  let at = 0;
  for (const c of chunks) {
    input.set(c, at);
    at += c.length;
  }
  const ratio = rate / SAMPLE_RATE;
  const count = Math.min(Math.floor(length / ratio), MAX_SECONDS * SAMPLE_RATE);
  const out = new DataView(new ArrayBuffer(44 + count * 2));
  const text = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i++) out.setUint8(offset + i, s.charCodeAt(i));
  };
  text(0, "RIFF");
  out.setUint32(4, 36 + count * 2, true);
  text(8, "WAVE");
  text(12, "fmt ");
  out.setUint32(16, 16, true);
  out.setUint16(20, 1, true); // PCM
  out.setUint16(22, 1, true); // mono
  out.setUint32(24, SAMPLE_RATE, true);
  out.setUint32(28, SAMPLE_RATE * 2, true);
  out.setUint16(32, 2, true);
  out.setUint16(34, 16, true);
  text(36, "data");
  out.setUint32(40, count * 2, true);
  for (let i = 0; i < count; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.max(start + 1, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end && j < length; j++) sum += input[j];
    const v = Math.max(-1, Math.min(1, sum / (end - start)));
    out.setInt16(44 + i * 2, v < 0 ? v * 0x8000 : v * 0x7fff, true);
  }
  return new Blob([out.buffer], { type: "audio/wav" });
}

export type MicError = "denied" | "unsupported" | "no-device" | "failed";

export function micErrorText(e: MicError): string {
  return {
    denied: "Microphone access was blocked. You can allow it in your browser settings, or type your message.",
    unsupported: "Voice input isn't available in this browser. Please type your message.",
    "no-device": "No microphone was found. Please type your message.",
    failed: "The microphone could not be started. Please type your message.",
  }[e];
}

export function classifyMicError(e: unknown): MicError {
  const name = (e as { name?: string } | null)?.name ?? "";
  if (name === "NotAllowedError" || name === "SecurityError") return "denied";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "no-device";
  if (name === "NotSupportedError" || name === "TypeError") return "unsupported";
  return "failed";
}

type AudioContextCtor = typeof AudioContext;
const audioContext = (): AudioContextCtor | undefined =>
  typeof window === "undefined" ? undefined
    : (window.AudioContext ?? (window as unknown as { webkitAudioContext?: AudioContextCtor }).webkitAudioContext);

export function voiceSupported(): boolean {
  return typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia && !!audioContext();
}

/** One push-to-talk recording. Stops itself at MAX_SECONDS. */
export class Recorder {
  private stream: MediaStream | null = null;
  private context: AudioContext | null = null;
  private node: ScriptProcessorNode | null = null;
  private chunks: Float32Array[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;
  rate = SAMPLE_RATE;
  /** Recent input levels (RMS of each captured block, 0 to 1), newest last. Drawn as the live
   * waveform; it is measured from the real microphone stream, never simulated. */
  levels: number[] = [];

  async start(onLimit: () => void): Promise<void> {
    const Ctor = audioContext();
    if (!Ctor || !navigator.mediaDevices?.getUserMedia) throw Object.assign(new Error(), { name: "NotSupportedError" });
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    // Ask for 16 kHz directly; browsers that ignore it are resampled in encodeWav.
    try {
      this.context = new Ctor({ sampleRate: SAMPLE_RATE });
    } catch {
      this.context = new Ctor();
    }
    this.rate = this.context.sampleRate;
    const source = this.context.createMediaStreamSource(this.stream);
    this.node = this.context.createScriptProcessor(4096, 1, 1);
    this.node.onaudioprocess = (e) => {
      const block = new Float32Array(e.inputBuffer.getChannelData(0));
      this.chunks.push(block);
      let sum = 0;
      for (const v of block) sum += v * v;
      this.levels.push(Math.min(1, Math.sqrt(sum / Math.max(block.length, 1)) * 4));
      if (this.levels.length > 64) this.levels.shift();
    };
    source.connect(this.node);
    this.node.connect(this.context.destination);
    this.timer = setTimeout(onLimit, MAX_SECONDS * 1000);
  }

  /** Ends the recording and returns it as WAV (in memory). */
  stop(): Blob {
    const clip = encodeWav(this.chunks, this.rate);
    this.release();
    return clip;
  }

  /** Ends the recording and throws the audio away. */
  cancel(): void {
    this.release();
  }

  private release(): void {
    if (this.timer) clearTimeout(this.timer);
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop()); // the browser's mic indicator goes off
    void this.context?.close();
    this.chunks = [];
    this.stream = null;
    this.node = null;
    this.context = null;
  }
}

/** Plays one reply at a time. Every play() gets a new generation: audio that arrives for an
 * older request (stopped, another message, another conversation) is dropped, never played. */
export class Player {
  private context: AudioContext | null = null;
  private source: AudioBufferSourceNode | null = null;
  private generation = 0;
  playing: string | null = null;
  paused = false;
  private listeners = new Set<() => void>();

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private onChange(): void {
    this.listeners.forEach((l) => l());
  }

  begin(messageId: string): number {
    this.stop();
    this.playing = messageId;
    this.onChange();
    return ++this.generation;
  }

  async play(generation: number, wav: ArrayBuffer): Promise<void> {
    if (generation !== this.generation) return; // stale: stopped or superseded meanwhile
    const Ctor = audioContext();
    if (!Ctor) throw new Error("Audio playback is not supported in this browser.");
    this.context ??= new Ctor();
    const buffer = await this.context.decodeAudioData(wav);
    if (generation !== this.generation) return;
    const source = this.context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.context.destination);
    source.onended = () => {
      if (this.source === source) {
        this.source = null;
        this.playing = null;
        this.onChange();
      }
    };
    this.source = source;
    if (this.context.state === "suspended") await this.context.resume();
    source.start();
  }

  pause(): void {
    void this.context?.suspend();
    this.paused = true;
    this.onChange();
  }

  resume(): void {
    void this.context?.resume();
    this.paused = false;
    this.onChange();
  }

  stop(): void {
    this.generation++;
    const source = this.source;
    this.source = null;
    try {
      source?.stop();
    } catch {
      /* already stopped */
    }
    if (this.paused) void this.context?.resume();
    this.paused = false;
    if (this.playing !== null) {
      this.playing = null;
      this.onChange();
    }
  }

  get current(): number {
    return this.generation;
  }
}

/** Puts a transcript into the message box without losing anything already typed. */
export function withTranscript(draft: string, transcript: string): string {
  const text = transcript.trim();
  if (!text) return draft;
  return draft.trim() ? `${draft.trimEnd()} ${text}` : text;
}
