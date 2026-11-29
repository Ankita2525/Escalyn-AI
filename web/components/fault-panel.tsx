"use client";

import { useState } from "react";
import { FAULT_MODES, FAULT_OPERATIONS } from "@/lib/actions";
import { api } from "@/lib/api";

/** Admin-only failure injection for the SANDBOX. Not available in production. */
export function FaultPanel({ token, tenantId }: { token: string | null; tenantId: string }) {
  const [operation, setOperation] = useState<string>("cancel");
  const [mode, setMode] = useState<string>("commit_then_timeout");
  const [status, setStatus] = useState("");

  async function call(method: "PUT" | "DELETE") {
    try {
      await api("/sandbox/faults", {
        method, token, tenantId,
        body: method === "PUT"
          ? { operation, mode, delay_ms: 5000, remaining: operation === "read" ? 2 : 1 }
          : undefined,
      });
      setStatus(method === "PUT" ? `Armed: the next ${operation} call will fail.` : "Cleared.");
    } catch (e) {
      setStatus((e as Error).message);
    }
  }

  return (
    <details className="card text-sm">
      <summary className="font-semibold">Failure demonstrations (sandbox)</summary>
      <div className="mt-3 space-y-2">
        <label className="block text-xs">
          Operation
          <select className="input mt-1" value={operation}
            onChange={(e) => setOperation(e.target.value)}>
            {FAULT_OPERATIONS.map((o) => <option key={o}>{o}</option>)}
          </select>
        </label>
        <label className="block text-xs">
          Failure
          <select className="input mt-1" value={mode} onChange={(e) => setMode(e.target.value)}>
            {FAULT_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
          </select>
        </label>
        <div className="flex gap-2">
          <button type="button" className="btn" onClick={() => void call("PUT")}>Arm</button>
          <button type="button" className="btn-secondary" onClick={() => void call("DELETE")}>
            Clear
          </button>
        </div>
        {status && <p role="status" className="text-slate-600">{status}</p>}
      </div>
    </details>
  );
}
