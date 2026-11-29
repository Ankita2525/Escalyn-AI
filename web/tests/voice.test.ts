import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  classifyMicError, encodeWav, MAX_SECONDS, micErrorText, Player, SAMPLE_RATE, withTranscript,
} from "@/lib/voice";

async function bytes(blob: Blob): Promise<DataView> {
  return new DataView(await blob.arrayBuffer());
}

describe("WAV encoding (the only format the API accepts)", () => {
  it("writes 16 kHz mono 16-bit PCM", async () => {
    const view = await bytes(encodeWav([new Float32Array(SAMPLE_RATE).fill(0.5)], SAMPLE_RATE));
    const tag = (o: number) => String.fromCharCode(...[0, 1, 2, 3].map((i) => view.getUint8(o + i)));
    expect([tag(0), tag(8), tag(12), tag(36)]).toEqual(["RIFF", "WAVE", "fmt ", "data"]);
    expect(view.getUint16(20, true)).toBe(1); // PCM
    expect(view.getUint16(22, true)).toBe(1); // mono
    expect(view.getUint32(24, true)).toBe(16000);
    expect(view.getUint16(34, true)).toBe(16);
    expect(view.getUint32(40, true)).toBe(SAMPLE_RATE * 2);
    expect(view.getUint32(4, true)).toBe(view.byteLength - 8);
  });
  it("resamples a 48 kHz device and caps the length at 30 seconds", async () => {
    const view = await bytes(encodeWav([new Float32Array(48000 * 40)], 48000));
    expect(view.getUint32(40, true)).toBe(MAX_SECONDS * SAMPLE_RATE * 2);
  });
  it("clips out-of-range samples instead of wrapping", async () => {
    const view = await bytes(encodeWav([Float32Array.from([2, -2])], SAMPLE_RATE));
    expect(view.getInt16(44, true)).toBe(32767);
    expect(view.getInt16(46, true)).toBe(-32768);
  });
});

describe("transcripts never replace or send anything by themselves", () => {
  it("is added to what the customer already typed", () => {
    expect(withTranscript("", " What is the return window? ")).toBe("What is the return window?");
    expect(withTranscript("Order A-1003:", "where is it")).toBe("Order A-1003: where is it");
    expect(withTranscript("keep me", "   ")).toBe("keep me");
  });
});

describe("microphone errors fall back to typing", () => {
  it("names the cause", () => {
    expect(classifyMicError({ name: "NotAllowedError" })).toBe("denied");
    expect(classifyMicError({ name: "NotFoundError" })).toBe("no-device");
    expect(classifyMicError({ name: "NotSupportedError" })).toBe("unsupported");
    expect(classifyMicError(new Error("x"))).toBe("failed");
    for (const e of ["denied", "no-device", "unsupported", "failed"] as const) {
      expect(micErrorText(e)).toMatch(/type your message/);
    }
  });
});

describe("playback never replays stale audio", () => {
  it("drops audio for a request that was stopped or superseded", async () => {
    const player = new Player();
    const first = player.begin("m1");
    const second = player.begin("m2"); // the customer pressed Listen on another reply
    expect(player.playing).toBe("m2");
    await player.play(first, new ArrayBuffer(8)); // arrives late: ignored, no AudioContext needed
    player.stop();
    expect(player.playing).toBeNull();
    await player.play(second, new ArrayBuffer(8)); // stopped meanwhile: ignored too
    expect(player.playing).toBeNull();
  });
  it("notifies every listener once per change and stops cleanly", () => {
    const player = new Player();
    let a = 0;
    let b = 0;
    const offA = player.subscribe(() => a++);
    player.subscribe(() => b++);
    player.begin("m1");
    offA();
    player.stop();
    expect([a, b]).toEqual([1, 2]);
  });
});

describe("no cloud speech recognition", () => {
  it("the widget never uses the browser's SpeechRecognition API", () => {
    for (const file of ["lib/voice.ts", "components/widget/voice-controls.tsx",
      "components/widget/widget-app.tsx"]) {
      const code = readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
      expect(code, file).not.toMatch(/SpeechRecognition|speechSynthesis/);
    }
  });
  it("embed.js delegates the microphone only when the page opts in", () => {
    const embed = readFileSync("public/embed.js", "utf8");
    expect(embed).toMatch(/data-allow-microphone"\) === "true"/);
    expect(embed.match(/setAttribute\("allow"/g)?.length).toBe(1);
  });
});
