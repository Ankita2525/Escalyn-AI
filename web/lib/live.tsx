"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { API_URL } from "./api";
import { coalesce, subscribe, type LiveEvent, type LiveStatus } from "./sse";

type Listener = (event: LiveEvent | null) => void; // null: (re)connected, fetch everything
type Live = { status: LiveStatus; listen: (listener: Listener) => () => void };

const Context = createContext<Live>({ status: "connecting", listen: () => () => {} });

/** One live connection per dashboard tab, shared by every page in it. */
export function LiveProvider({ token, tenantId, children }: {
  token: string;
  tenantId: string;
  children: React.ReactNode;
}) {
  const listeners = useRef(new Set<Listener>());
  const [status, setStatus] = useState<LiveStatus>("connecting");

  useEffect(() => {
    const emit = (event: LiveEvent | null) => listeners.current.forEach((l) => l(event));
    return subscribe({
      url: `${API_URL}/api/v1/events`,
      headers: { Authorization: `Bearer ${token}`, "X-Tenant-Id": tenantId },
      onSync: () => emit(null),
      onEvent: emit,
      onStatus: setStatus,
    });
  }, [token, tenantId]);

  const listen = useCallback((listener: Listener) => {
    listeners.current.add(listener);
    return () => void listeners.current.delete(listener);
  }, []);

  return <Context.Provider value={{ status, listen }}>{children}</Context.Provider>;
}

export const useLiveStatus = () => useContext(Context).status;

/** Runs `load` now, and again whenever a matching event arrives or the stream reconnects.
 * Returns a function to refresh after the person's own changes. `load` must be memoized. */
export function useLiveData(
  load: () => Promise<void>,
  match: (event: LiveEvent) => boolean = () => true,
): () => void {
  const { listen } = useContext(Context);
  const matcher = useRef(match);
  const runner = useRef<() => void>(() => {});
  useEffect(() => {
    matcher.current = match;
  });
  useEffect(() => {
    runner.current = coalesce(load);
    runner.current();
    return listen((event) => {
      if (event === null || matcher.current(event)) runner.current();
    });
  }, [load, listen]);
  return useCallback(() => runner.current(), []);
}
