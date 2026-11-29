"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, API_URL, ApiError } from "@/lib/api";
import { stillPending, type ThreadMessage } from "@/lib/chat";
import { coalesce, subscribe, type LiveStatus } from "@/lib/sse";
import { sendWhenTurnFree } from "@/lib/turn";
import {
  loadSaved, persist, type CustomerAction, type CustomerStatus, type Saved,
} from "@/lib/widget";

export type Pending = { clientId: string; content: string; failed: boolean };
export type Verification = { verified: boolean; name: string | null; email: string | null };
const storage = () => window.localStorage;
const EXPIRED = "Your chat session ended. Send a message to start a new chat.";

export function useChat(publicKey: string) {
  const [saved, setSaved] = useState<Saved | null>(null);
  const savedRef = useRef<Saved | null>(null);
  const starting = useRef<Promise<Saved> | null>(null);
  const [messages, setMessages] = useState<ThreadMessage[]>([]);
  const [actions, setActions] = useState<CustomerAction[]>([]);
  const [status, setStatus] = useState<CustomerStatus | null>(null);
  const [verification, setVerification] = useState<Verification | null>(null);
  const [pending, setPending] = useState<Pending[]>([]);
  const [sending, setSending] = useState(0); // message requests not yet answered
  const [live, setLive] = useState<LiveStatus | "idle">("idle");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const keep = useCallback((value: Saved | null) => {
    savedRef.current = value;
    persist(publicKey, value, storage);
    setSaved(value);
  }, [publicKey]);

  const clear = useCallback(() => {
    keep(null);
    setMessages([]);
    setActions([]);
    setStatus(null);
    setVerification(null);
    setPending([]);
    setLive("idle");
  }, [keep]);

  const fail = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) {
      clear();
      setError(EXPIRED);
    } else setError((e as Error).message);
  }, [clear]);

  useEffect(() => {
    // Read after mount: the server render has no localStorage.
    const found = loadSaved(publicKey, storage);
    savedRef.current = found;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSaved(found);
  }, [publicKey]);

  const token = saved?.token;
  const conversationId = saved?.conversationId;

  const refreshRef = useRef<() => void>(() => {});
  const refresh = useCallback(() => refreshRef.current(), []);
  useEffect(() => {
    refreshRef.current = coalesce(async () => {
        const chat = savedRef.current;
        if (!chat) return;
        const base = `/public/conversations/${chat.conversationId}`;
        const auth = { token: chat.token };
        try {
          const [thread, requests, state, who] = await Promise.all([
            api<ThreadMessage[]>(`${base}/messages`, auth),
            api<CustomerAction[]>(`${base}/actions`, auth),
            api<CustomerStatus>(base, auth),
            api<Verification>("/public/verify/status", auth),
          ]);
          if (savedRef.current !== chat) return; // the chat changed while loading
          setMessages(thread);
          setActions(requests);
          setStatus(state);
          setVerification(who);
          setPending((items) => stillPending(items, thread));
        } catch (e) {
          if (savedRef.current === chat) fail(e);
        }
    });
  }, [fail]);

  useEffect(() => {
    if (!token || !conversationId) return;
    return subscribe({
      url: `${API_URL}/api/v1/public/conversations/${conversationId}/events`,
      headers: { Authorization: `Bearer ${token}` },
      onSync: refresh,
      onEvent: refresh,
      onStatus: (next) => {
        setLive(next);
        if (next === "unauthorized") {
          clear();
          setError(EXPIRED);
        }
      },
    });
  }, [token, conversationId, refresh, clear]);

  const ensureChat = useCallback((): Promise<Saved> => {
    if (savedRef.current) return Promise.resolve(savedRef.current);
    starting.current ??= (async () => {
      const session = await api<{ token: string; expires_at: string }>("/public/sessions", {
        method: "POST", body: { widget_public_key: publicKey },
      });
      const conversation = await api<{ id: string }>("/public/conversations", {
        method: "POST", token: session.token,
      });
      const value = {
        token: session.token, expiresAt: session.expires_at, conversationId: conversation.id,
      };
      keep(value);
      return value;
    })().finally(() => {
      starting.current = null;
    });
    return starting.current;
  }, [publicKey, keep]);

  const deliver = useCallback(async (item: Pending) => {
    setError("");
    setPending((all) => [
      ...all.filter((p) => p.clientId !== item.clientId), { ...item, failed: false },
    ]);
    setSending((n) => n + 1);
    try {
      const chat = await ensureChat();
      await sendWhenTurnFree(
        () => api(`/public/conversations/${chat.conversationId}/messages`, {
          method: "POST", token: chat.token,
          body: { content: item.content, client_id: item.clientId },
        }),
        { stillWanted: () => savedRef.current === chat },
      );
    } catch (e) {
      // Retrying with the same client_id can never store or answer the message twice.
      setPending((all) =>
        all.map((p) => (p.clientId === item.clientId ? { ...p, failed: true } : p)),
      );
      fail(e);
    } finally {
      setSending((n) => n - 1);
    }
    refresh();
  }, [ensureChat, fail, refresh]);

  // A turn that ends without publishing emits no event, so check while one is running.
  const assistantWorking = status?.assistant_working === true;
  useEffect(() => {
    if (!assistantWorking) return;
    const timer = setInterval(refresh, 2000);
    return () => clearInterval(timer);
  }, [assistantWorking, refresh]);

  const run = useCallback(async <T,>(work: (chat: Saved) => Promise<T>): Promise<T | null> => {
    setBusy(true);
    setError("");
    try {
      return await work(await ensureChat());
    } catch (e) {
      fail(e);
      return null;
    } finally {
      refresh();
      setBusy(false);
    }
  }, [ensureChat, fail, refresh]);

  return {
    saved, messages, actions, status, verification, pending, sending, live, error, busy,
    ensureChat,
    send: (content: string) =>
      deliver({ clientId: crypto.randomUUID(), content, failed: false }),
    retry: deliver,
    decide: (action: CustomerAction, verb: "confirm" | "cancel") =>
      run((chat) =>
        api(`/public/actions/${action.id}/${verb}`, {
          method: "POST", token: chat.token,
          body: verb === "confirm" ? { params_hash: action.params_hash } : undefined,
        })),
    startVerification: (email: string) =>
      run(async (chat) =>
        (await api<{ message: string }>("/public/verify/start", {
          method: "POST", token: chat.token, body: { email },
        })).message),
    completeVerification: async (code: string) =>
      (await run(async (chat) => {
        await api("/public/verify/complete", { method: "POST", token: chat.token, body: { code } });
        return true;
      })) === true,
    /** A fresh read of who the backend currently says this session is (used before resuming). */
    checkVerification: async (): Promise<Verification | null> => {
      const chat = savedRef.current;
      if (!chat) return null;
      try {
        const who = await api<Verification>("/public/verify/status", { token: chat.token });
        if (savedRef.current === chat) setVerification(who);
        return who;
      } catch (e) {
        fail(e);
        return null;
      }
    },
    requestHuman: () =>
      run((chat) =>
        api(`/public/conversations/${chat.conversationId}/human`, {
          method: "POST", token: chat.token,
        })),
    newConversation: () =>
      run(async (chat) => {
        const next = await api<{ id: string }>("/public/conversations", {
          method: "POST", token: chat.token,
        });
        setMessages([]);
        setActions([]);
        setStatus(null);
        keep({ ...chat, conversationId: next.id });
      }),
    end: async () => {
      const chat = savedRef.current;
      clear();
      setError("");
      if (chat) {
        await api("/public/sessions/end", { method: "POST", token: chat.token }).catch(() => {
          setError("Could not reach the server to end the session. It will expire on its own.");
        });
      }
    },
  };
}
