"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "@/components/icons";
import { MessageList } from "@/components/chat/message-list";
import { composerBusy } from "@/lib/turn";
import { continueLabel, canResume, firstName, pendingQuestion } from "@/lib/pending";
import {
  isScenario, SCENARIO_DRAFT, safeBrand, textOn, trustedParent, WIDGET_COMMAND, WIDGET_MESSAGE, type Scenario, type WidgetConfig,
} from "@/lib/widget";
import { useChat } from "./use-chat";
import { WidgetActions } from "./widget-actions";
import { WidgetVerify } from "./widget-verify";
import { SimulationNotice } from "./simulation-notice";
import { ListenControls, VoiceInput } from "./voice-controls";
import { Player, withTranscript } from "@/lib/voice";

const CONNECTION = {
  idle: "",
  connecting: "Connecting…",
  live: "",
  reconnecting: "Connection lost. Reconnecting…",
  unauthorized: "Session ended",
};

export function WidgetApp({ publicKey, config, parent }: {
  publicKey: string;
  config: WidgetConfig;
  parent: string | null;
}) {
  const chat = useChat(publicKey);
  const [player] = useState(() => new Player());
  const [transcribed, setTranscribed] = useState<"real" | "simulated" | null>(null);
  const voice = config.voice_available === true;
  const ensureChat = chat.ensureChat;
  const getChat = useCallback(async () => {
    const saved = await ensureChat();
    return { token: saved.token, conversationId: saved.conversationId };
  }, [ensureChat]);
  const conversationId = chat.saved?.conversationId;
  const [embedded, setEmbedded] = useState<boolean | null>(null);
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [seen, setSeen] = useState(0);
  const [confirmHuman, setConfirmHuman] = useState(false);
  const [hint, setHint] = useState("");
  const [proved, setProved] = useState<{ email: string | null; conv: string } | null>(null);
  const [resumeNote, setResumeNote] = useState("");
  const resuming = useRef(false);
  const launcher = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const log = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);
  // Never replay a reply after the conversation changes or the widget closes.
  useEffect(() => player.stop(), [player, conversationId, open]);

  useEffect(() => {
    const inFrame = window.parent !== window;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setEmbedded(inFrame);
    if (!inFrame) setOpen(true);
  }, []);

  // Tell the embedding page how big to make the frame. Nothing else crosses the boundary:
  // no tokens, no messages.
  useEffect(() => {
    const target = trustedParent(parent, config.allowed_origins);
    if (embedded && target) {
      window.parent.postMessage(
        { type: WIDGET_MESSAGE, open, position: config.position, voice }, target,
      );
    }
  }, [embedded, open, parent, config, voice]);

  useEffect(() => {
    if (open) input.current?.focus();
    else if (wasOpen.current) launcher.current?.focus();
    wasOpen.current = open;
  }, [open]);

  // The storefront can ask the widget to open and prepare a starting point (never to send anything).
  useEffect(() => {
    const target = trustedParent(parent, config.allowed_origins);
    if (!embedded || !target) return;
    const onMessage = (e: MessageEvent) => {
      if (e.origin !== target || e.source !== window.parent) return;
      const d = e.data as { type?: string; scenario?: unknown } | null;
      if (!d || d.type !== WIDGET_COMMAND || !isScenario(d.scenario)) return;
      prepare(d.scenario);
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [embedded, parent, config, voice]);

  const replies = chat.messages.filter((m) => m.role !== "customer").length;
  if (open && seen !== replies) setSeen(replies);
  const unread = open ? 0 : Math.max(replies - seen, 0);

  useEffect(() => {
    // Keep the newest message in view; the welcome screen stays at its top.
    if (open && log.current) log.current.scrollTop = chat.messages.length + chat.pending.length === 0 ? 0 : log.current.scrollHeight;
  }, [open, chat.messages.length, chat.pending.length, chat.actions.length, verifying]);

  const human = chat.status?.owner_type === "human";
  const resolved = chat.status?.status === "resolved";
  const waiting = chat.pending.some((p) => !p.failed);
  const working = !human && (chat.status?.assistant_working || waiting);
  const locked = composerBusy({
    sending: chat.sending,
    assistantWorking: chat.status?.assistant_working === true,
    humanOwned: human,
  });
  const brandColor = safeBrand(config.brand_color);
  const brandVars = { "--w-brand": brandColor, "--w-brand-ink": textOn(brandColor) } as React.CSSProperties;
  const fresh = chat.messages.length === 0 && chat.pending.length === 0;
  const openActions = chat.actions.slice(0, 3);

  function prepare(scenario: Scenario) {
    setOpen(true);
    setVerifying(false);
    setHint("");
    setConfirmHuman(false);
    const text = SCENARIO_DRAFT[scenario];
    if (text !== undefined) setDraft(text);
    if (scenario === "human") setConfirmHuman(true);
    if (scenario === "voice") setHint(voice ? "Press Speak to dictate a question. You review the text before anything is sent." : "Voice isn't enabled for this business, so please type your message.");
    setTimeout(() => input.current?.focus(), 50);
  }

  // Verification continuity: the question that was waiting for verification (derived from this
  // conversation only, never stored) and the identity that proved itself while it waited.
  const question = pendingQuestion(chat.messages);
  const verifiedNow = chat.verification?.verified === true;
  if (question && verifiedNow && (!proved || proved.conv !== conversationId)) {
    setProved({ email: chat.verification?.email ?? null, conv: conversationId ?? "" });
  }
  if (!question && proved) setProved(null);
  const offerContinue = !!question && verifiedNow && !!proved && proved.conv === conversationId && !resolved && !human;
  async function resume() {
    if (!question || resuming.current) return; // a second click while the first is working does nothing
    resuming.current = true;
    setResumeNote("");
    try {
      const now = await chat.checkVerification();
      if (!canResume(proved, now)) {
        setProved(null);
        setResumeNote("Your verification changed or expired, so I haven't continued. Please verify again.");
        return;
      }
      setProved(null);
      await chat.send(question);
    } finally {
      resuming.current = false;
    }
  }

  // Owned by "human" means the conversation is with the support team's queue (the AI is suppressed).
  // A person is shown as present only once one has actually written in this conversation: the
  // customer API deliberately exposes no operator identity or assignment.
  const joined = human && chat.messages.some((m) => m.role === "operator");
  const waitingForPerson = human && !joined;
  const operatorName = null as string | null;

  const submit = (e?: React.FormEvent) => {
    e?.preventDefault();
    const content = draft.trim();
    // Enter goes through the same lock as the button; the typed text stays in the box.
    if (!content || resolved || locked) return;
    setDraft("");
    setTranscribed(null);
    void chat.send(content);
  };

  if (embedded === null) return null;
  const side = config.position === "left" ? "left-0" : "right-0";
  const ink = textOn(brandColor);
  const mark = { backgroundColor: brandColor, color: ink };

  return (
    <div className="fixed inset-0 bg-transparent" style={brandVars}>
      {!open && (
        <button ref={launcher} type="button" onClick={() => setOpen(true)} style={mark}
          aria-label={`Open chat with ${config.display_name}${unread ? `, ${unread} new` : ""}`}
          aria-expanded="false"
          className={`absolute bottom-2 ${side} mx-2 flex h-14 items-center gap-2 rounded-full pl-4 pr-5 text-[15px] font-semibold shadow-xl transition duration-200 hover:-translate-y-0.5 hover:shadow-2xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900`}>
          <Icon name="chat" className="h-5 w-5" />
          <span>Need help?</span>
          {unread > 0 && (
            <span aria-hidden="true" className="absolute -right-1 -top-1 min-w-5 rounded-full bg-red-700 px-1 text-xs text-white">{unread}</span>
          )}
        </button>
      )}
      <div role="dialog" aria-label={config.display_name} hidden={!open}
        onKeyDown={(e) => { if (e.key === "Escape" && embedded) setOpen(false); }}
        className={`${open ? "flex" : "hidden"} h-full w-full flex-col overflow-hidden border border-slate-200 bg-white ${embedded ? "sm:rounded-[1.75rem] sm:shadow-2xl" : "mx-auto max-w-md"}`}>
        <header className="flex items-center gap-3 border-b border-slate-200 px-5 py-4" style={{ background: "var(--surface-raised)" }}>
          <span aria-hidden="true" className="grid h-11 w-11 shrink-0 place-items-center rounded-full" style={mark}>
            <Icon name={joined ? "user" : "headset"} className="h-5 w-5" />
          </span>
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-lg font-semibold leading-tight" style={{ fontFamily: "var(--font-display)" }}>{config.display_name}</h1>
            <p className="flex items-center gap-1.5 text-xs text-slate-600">
              <span aria-hidden="true" className="inline-block h-2 w-2 rounded-full" style={{ background: waitingForPerson ? "var(--amber-text)" : "var(--jade)" }} />
              {joined ? "You're with our support team" : waitingForPerson ? "Waiting for a support specialist" : "AI-powered assistance"}
            </p>
          </div>
          {embedded && (
            <div className="flex items-center gap-1">
              <button type="button" aria-label="Minimize chat" title="Minimize (keeps this conversation)" onClick={() => setOpen(false)}
                className="rounded-full p-2 text-slate-600 hover:bg-slate-100 focus-visible:outline-2"><Icon name="minus" className="h-4 w-4" /></button>
              <button type="button" aria-label="End chat" title="End chat and close" onClick={() => { setVerifying(false); setOpen(false); void chat.end(); }}
                className="rounded-full p-2 text-slate-600 hover:bg-slate-100 focus-visible:outline-2"><Icon name="x" className="h-4 w-4" /></button>
            </div>
          )}
        </header>
        <SimulationNotice simulated={config.simulated === true} />
        {human && (
          <p role="status" className="flex items-start gap-2 border-b px-5 py-2.5 text-sm"
            style={{ borderColor: "var(--line)", background: joined ? "var(--jade-soft)" : "var(--amber-soft)", color: joined ? "var(--jade-text)" : "var(--amber-text)" }}>
            <Icon name={joined ? "check" : "clock"} className="mt-0.5 h-4 w-4" />
            <span>{joined
              ? `${operatorName ? `${firstName(operatorName)} from our support team has` : "A support specialist has"} joined this conversation. The AI assistant will not reply while they are here.`
              : "Your request has reached our support team. A specialist will reply here when one is available; the AI assistant won't answer in the meantime. You can keep typing."}</span>
          </p>
        )}

        <div ref={log} className="flex-1 space-y-4 overflow-y-auto p-5">
          {confirmHuman && !human && !resolved && (
            <div className="rounded-2xl border border-slate-200 p-4 text-sm">
              <p className="font-semibold">Connect with a support specialist?</p>
              <p className="mt-1 text-slate-600">This asks our team to join. Nobody is connected until they actually take over; you will see it here.</p>
              <div className="mt-3 flex gap-2">
                <button type="button" className="btn" disabled={chat.busy} style={mark} onClick={() => { setConfirmHuman(false); void chat.requestHuman(); }}>Request a support specialist</button>
                <button type="button" className="btn-secondary" onClick={() => setConfirmHuman(false)}>Not now</button>
              </div>
            </div>
          )}
          {fresh && !resolved ? (
            <section aria-label="How can we help">
              <p className="text-[11px] font-bold uppercase tracking-[.14em] text-slate-600">Welcome to {config.display_name.split(" ")[0]}</p>
              <h2 className="mt-1.5 text-[1.65rem] font-semibold leading-tight" style={{ fontFamily: "var(--font-display)" }}>How can we help you today?</h2>
              <p className="mt-1.5 text-sm leading-relaxed text-slate-600">{config.welcome_message}</p>
              <ul className="mt-4 space-y-2">
                {([
                  ["track", "package", "Track my order", "Check your delivery status"],
                  ["refund", "refresh", "Returns & refunds", "Get help with a recent purchase"],
                  ["policies", "book", "Store policies", "Find answers to common questions"],
                  ["human", "headset", "Talk to our team", "Connect with a support specialist"],
                ] as const).map(([id, icon, title, sub]) => (
                  <li key={id}>
                    <button type="button" onClick={() => prepare(id)}
                      className="flex w-full items-center gap-3.5 rounded-2xl border border-slate-200 px-4 py-2.5 text-left transition hover:border-indigo-300 hover:bg-slate-50">
                      <Icon name={icon} className="h-5 w-5 text-indigo-700" />
                      <span className="flex-1"><span className="block font-semibold">{title}</span><span className="block text-sm text-slate-600">{sub}</span></span>
                      <Icon name="chevr" className="h-4 w-4 text-slate-500" />
                    </button>
                  </li>
                ))}
              </ul>
              <p className="mt-3 flex items-center gap-2 text-sm text-slate-600"><Icon name="shield" className="h-4 w-4" />Your account details require identity verification.</p>
              <p className="mt-1 text-xs text-slate-600">Choosing a topic only prepares your message; you decide when to send it.</p>
            </section>
          ) : (
            <p className="mr-10 rounded-2xl rounded-bl-md border border-slate-200 bg-white p-3.5 text-[15px] leading-relaxed">{config.welcome_message}</p>
          )}
          <div role="log" aria-label="Conversation" aria-live="polite">
            <MessageList messages={chat.messages} view="customer"
              extra={voice ? (m) => m.speakable && (m.role === "ai" || m.role === "operator") ? (
                <ListenControls messageId={m.id} player={player} getChat={getChat} />
              ) : null : undefined} />
          </div>
          {chat.pending.map((p) => (
            <div key={p.clientId} className="ml-10">
              <p className="whitespace-pre-wrap break-words rounded-2xl rounded-br-md border border-dashed border-slate-400 bg-slate-100 p-2.5 text-sm">{p.content}</p>
              {p.failed ? (
                <p className="mt-0.5 text-xs text-red-700">Not confirmed.{" "}
                  <button type="button" className="underline" onClick={() => void chat.retry(p)}>Retry</button></p>
              ) : (
                <p className="mt-0.5 text-xs text-slate-600">Sending…</p>
              )}
            </div>
          ))}
          {offerContinue && (
            <section aria-label="Identity verified" className="space-y-2.5">
              <div className="flex items-start gap-3 rounded-2xl border p-4" style={{ borderColor: "var(--jade-line)", background: "var(--jade-soft)" }}>
                <Icon name="shield" className="mt-0.5 h-5 w-5" />
                <div><p className="font-semibold">Identity verified successfully</p><p className="text-sm text-slate-600">Verified as {chat.verification?.name}</p></div>
              </div>
              <div className="rounded-2xl rounded-bl-md border border-slate-200 bg-white p-3.5">
                <p className="text-[15px]">Thanks, {firstName(chat.verification?.name ?? null)}! You&apos;re verified. Would you like me to {continueLabel(question!).toLowerCase().replace(" my ", " your ")}?</p>
                <button type="button" className="mt-3 w-full rounded-xl border border-slate-300 px-4 py-2.5 font-semibold hover:bg-slate-100 disabled:opacity-50"
                  disabled={chat.busy || chat.sending > 0 || locked} onClick={() => void resume()}>{continueLabel(question!)}</button>
              </div>
            </section>
          )}
          {resumeNote && <p role="status" className="text-sm text-amber-900">{resumeNote}</p>}
          <p role="status" className="flex items-center gap-2 text-xs text-slate-600">
            {working && (
              <span aria-hidden="true" className="inline-flex gap-1">
                {[0, 1, 2].map((i) => <span key={i} className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-500" style={{ animationDelay: `${i * 150}ms` }} />)}
              </span>
            )}
            {working ? "The assistant is checking and validating an answer…" : ""}
          </p>
          <WidgetActions actions={openActions} busy={chat.busy} decide={(action, verb) => void chat.decide(action, verb)} />
          {verifying && !chat.verification?.verified && (
            <WidgetVerify busy={chat.busy} sandbox={config.sandbox}
              start={chat.startVerification} complete={chat.completeVerification} close={() => setVerifying(false)} />
          )}
        </div>

        {(chat.error || CONNECTION[chat.live]) && (
          <p role="alert" className="border-t border-amber-300 bg-amber-50 px-4 py-1.5 text-xs text-amber-900">{chat.error || CONNECTION[chat.live]}</p>
        )}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-slate-200 px-5 py-2 text-xs">
          {chat.verification?.verified ? (
            <span className="inline-flex items-center gap-1 font-semibold" style={{ color: "var(--jade-text)" }}><Icon name="check" className="h-3 w-3" />Verified: {chat.verification.name}</span>
          ) : (
            <button type="button" className="inline-flex items-center gap-1 rounded-full border border-slate-300 px-2.5 py-0.5 font-semibold hover:bg-slate-100" onClick={() => setVerifying(true)}>
              <Icon name="lock" className="h-3 w-3" />Verify identity
            </button>
          )}
          {!human && !resolved && !waitingForPerson && (
            <button type="button" className="font-medium underline" disabled={chat.busy} onClick={() => void chat.requestHuman()}>Talk to a person</button>
          )}
        </div>
        {resolved ? (
          <div className="border-t border-slate-200 p-4 text-sm">
            <p>This conversation is resolved.</p>
            <button type="button" className="btn mt-2" disabled={chat.busy} onClick={() => void chat.newConversation()}>Start a new conversation</button>
          </div>
        ) : (
          <>
            {voice && (
              <VoiceInput publicKey={publicKey} disabled={resolved} getChat={getChat} player={player}
                onTranscript={(text, simulated) => {
                  setDraft((d) => withTranscript(d, text));
                  setTranscribed(simulated ? "simulated" : "real");
                  input.current?.focus();
                }} />
            )}
            {hint && <p className="bg-white px-5 pt-1 text-xs text-slate-700">{hint}</p>}
            {transcribed && (
              <p className="bg-white px-5 pt-1 text-xs text-slate-700">
                {transcribed === "simulated" ? "Simulated transcription (test speech engine). " : ""}
                Nothing is sent until you press Send.
              </p>
            )}
            <form onSubmit={submit} className="flex items-end gap-2 px-4 pb-1 pt-3">
              <label className="sr-only" htmlFor="w-message">Your message</label>
              <textarea id="w-message" ref={input} rows={2} maxLength={4000}
                className="input resize-none !rounded-2xl !px-4 !py-3" placeholder="Type your message…" value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); }
                }} />
              <button style={mark} disabled={!draft.trim() || locked}
                className="grid h-12 w-12 shrink-0 place-items-center rounded-full shadow-sm transition hover:scale-105 disabled:opacity-50">
                <Icon name="send" className="h-5 w-5" /><span className="sr-only">Send</span>
              </button>
            </form>
          </>
        )}
        <p className="px-4 pb-3 pt-1 text-center text-xs text-slate-600">Powered by Escalyn AI{config.sandbox ? " · Sandbox demo" : ""}</p>
      </div>
    </div>
  );
}
