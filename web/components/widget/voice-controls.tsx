"use client";

import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/icons";
import { API_URL } from "@/lib/api";
import {
  classifyMicError, MAX_SECONDS, micErrorText, Player, Recorder, voiceSupported,
} from "@/lib/voice";

type Chat = { token: string; conversationId: string };
type Phase = "idle" | "consent" | "starting" | "recording" | "transcribing";
const CONSENT_KEY = "escalyn:voice-consent";

/** Push-to-talk. The transcript is handed to the message box; this component never sends. */
export function VoiceInput({ publicKey, disabled, getChat, player, onTranscript }: {
  publicKey: string;
  disabled: boolean;
  getChat: () => Promise<Chat>;
  player: Player;
  onTranscript: (text: string, simulated: boolean) => void;
}) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [seconds, setSeconds] = useState(0);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const recorder = useRef<Recorder | null>(null);
  const request = useRef<AbortController | null>(null);
  const tick = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => () => {  // leaving the widget: microphone off, nothing sent
    recorder.current?.cancel();
    request.current?.abort();
    if (tick.current) clearInterval(tick.current);
  }, []);

  const consented = () => {
    try {
      return window.localStorage.getItem(`${CONSENT_KEY}:${publicKey}`) === "yes";
    } catch {
      return false;
    }
  };

  const stopTimer = () => {
    if (tick.current) clearInterval(tick.current);
    tick.current = null;
  };

  async function start() {
    setError("");
    setNote("");
    if (!voiceSupported()) {
      setError(micErrorText("unsupported"));
      return;
    }
    if (!consented()) {
      setPhase("consent");
      return;
    }
    player.stop(); // barge-in: the customer speaking stops any reply being read
    setPhase("starting");
    const r = new Recorder();
    try {
      await r.start(() => void finish());
    } catch (e) {
      r.cancel();
      setPhase("idle");
      setError(micErrorText(classifyMicError(e)));
      return;
    }
    recorder.current = r;
    setSeconds(0);
    const began = Date.now();
    tick.current = setInterval(() => setSeconds(Math.floor((Date.now() - began) / 1000)), 250);
    setPhase("recording");
  }

  function cancel() {
    recorder.current?.cancel();
    recorder.current = null;
    request.current?.abort();
    request.current = null;
    stopTimer();
    setPhase("idle");
    setNote("Recording discarded.");
  }

  async function finish() {
    const r = recorder.current;
    if (!r) return;
    recorder.current = null;
    stopTimer();
    const clip = r.stop();
    setPhase("transcribing");
    const controller = new AbortController();
    request.current = controller;
    try {
      const chat = await getChat();
      const res = await fetch(
        `${API_URL}/api/v1/public/conversations/${chat.conversationId}/voice/transcribe`,
        { method: "POST", body: clip, signal: controller.signal,
          headers: { Authorization: `Bearer ${chat.token}`, "Content-Type": "audio/wav" } },
      );
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(data?.detail ?? "Voice is unavailable right now. Please type your message.");
      if (data.no_speech || !data.text) {
        setNote("We didn't hear any speech. Try again, or type your message.");
      } else {
        onTranscript(data.text, data.simulated === true);
        setNote("Transcript added to the message box. Check it (especially order numbers), then press Send.");
      }
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    } finally {
      if (request.current === controller) request.current = null;
      setPhase("idle");
    }
  }

  const busy = phase === "starting" || phase === "transcribing";
  return (
    <div className="border-t border-slate-200 bg-white px-3 pt-2 text-xs">
      {phase === "consent" && (
        <div role="dialog" aria-label="Allow voice input" className="mb-2 rounded-xl border border-slate-300 bg-slate-50 p-3">
          <p className="flex items-center gap-1.5 text-sm font-semibold"><Icon name="mic" className="h-4 w-4" />Voice input</p>
          <p className="mt-1 text-slate-700">
            Voice input records only while the red indicator is on. The recording is sent to this
            shop&apos;s own support server to be turned into text, then deleted; it is never
            stored. You can check and edit the text before sending. Voice is never used to
            confirm a refund or any other request.
          </p>
          <div className="mt-2 flex items-center gap-3">
            <button type="button" className="btn" onClick={() => {
              try {
                window.localStorage.setItem(`${CONSENT_KEY}:${publicKey}`, "yes");
              } catch {
                /* consent then lasts for this page only */
              }
              setPhase("idle");
              void start();
            }}>Allow microphone</button>
            <button type="button" className="font-medium underline" onClick={() => setPhase("idle")}>Not now</button>
          </div>
        </div>
      )}
      {phase === "recording" ? (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-red-300 bg-red-50 p-2.5">
          <span className="flex items-center gap-1.5 font-semibold text-red-800">
            <span aria-hidden="true" className="inline-block h-2.5 w-2.5 animate-pulse rounded-full bg-red-600" />
            Recording {formatTime(seconds)} / {formatTime(MAX_SECONDS)}
          </span>
          <Waveform levels={() => recorder.current?.levels ?? []} />
          <span className="ml-auto flex items-center gap-3">
            <button type="button" className="btn" onClick={() => void finish()}>Stop and transcribe</button>
            <button type="button" className="font-medium underline" onClick={cancel}>Cancel</button>
          </span>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" disabled={disabled || busy} onClick={() => void start()}
            aria-label="Speak your message (push to talk)"
            className="inline-flex items-center gap-1.5 rounded-full border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-100 disabled:opacity-50">
            <Icon name="mic" className="h-3.5 w-3.5" />Speak
          </button>
          {phase === "transcribing" && (
            <span className="flex items-center gap-2 rounded-full bg-slate-100 px-3 py-1.5">
              <span aria-hidden="true" className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-slate-400 border-t-transparent" />
              Turning your recording into text…
              <button type="button" className="font-medium underline" onClick={cancel}>Cancel</button>
            </span>
          )}
        </div>
      )}
      <p role="status" aria-live="polite" className="mt-1 text-slate-700">
        {phase === "recording" ? "Recording. Press Stop when you are done." : note}
      </p>
      {error && <p role="alert" className="mt-1 text-red-800">{error}</p>}
    </div>
  );
}

/** Live input level, drawn from the real microphone stream (Recorder.levels). With reduced motion
 * it refreshes more slowly and has no easing, but still shows the true level. */
function Waveform({ levels }: { levels: () => number[] }) {
  const [bars, setBars] = useState<number[]>([]);
  useEffect(() => {
    const slow = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const t = setInterval(() => setBars(levels().slice(-32)), slow ? 500 : 90);
    return () => clearInterval(t);
  }, [levels]);
  return (
    <span aria-hidden="true" className="flex h-8 min-w-[6rem] flex-1 items-center gap-[2px]">
      {Array.from({ length: 32 }, (_, i) => {
        const v = bars[bars.length - 32 + i] ?? 0;
        return <span key={i} className="w-[3px] rounded-full" style={{ height: `${Math.max(8, v * 100)}%`, background: "var(--rose-text)", opacity: v ? 1 : .35 }} />;
      })}
    </span>
  );
}

function formatTime(s: number): string {
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Listen / Pause / Stop for one message the API marked speakable. Never plays on its own. */
export function ListenControls({ messageId, player, getChat }: {
  messageId: string;
  player: Player;
  getChat: () => Promise<Chat>;
}) {
  const [, rerender] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => player.subscribe(() => rerender((n) => n + 1)), [player]);
  const mine = player.playing === messageId;

  async function listen() {
    setError("");
    const generation = player.begin(messageId);
    setLoading(true);
    try {
      const chat = await getChat();
      const res = await fetch(
        `${API_URL}/api/v1/public/conversations/${chat.conversationId}/messages/${messageId}/speech`,
        { method: "POST", headers: { Authorization: `Bearer ${chat.token}` } },
      );
      if (!res.ok) {
        const data = await res.json().catch(() => null);
        throw new Error(data?.detail ?? "Audio is unavailable right now. The text is on screen.");
      }
      await player.play(generation, await res.arrayBuffer());
    } catch (e) {
      if (player.current === generation) player.stop();
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <span className="mt-1 inline-flex items-center gap-2 text-xs">
      {!mine ? (
        <button type="button" className="inline-flex items-center gap-1 rounded-full border border-slate-300 px-2 py-0.5 font-medium hover:bg-slate-100" onClick={() => void listen()}
          aria-label="Listen to this reply"><Icon name="speaker" className="h-3 w-3" />Listen</button>
      ) : loading ? (
        <span>Preparing audio…</span>
      ) : (
        <>
          {player.paused
            ? <button type="button" className="underline" onClick={() => player.resume()}>Resume</button>
            : <button type="button" className="underline" onClick={() => player.pause()}>Pause</button>}
          <button type="button" className="underline" onClick={() => player.stop()}
            aria-label="Stop reading this reply">Stop</button>
        </>
      )}
      {error && <span role="alert" className="text-red-800">{error}</span>}
    </span>
  );
}
