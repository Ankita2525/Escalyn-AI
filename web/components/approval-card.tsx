"use client";

import Link from "next/link";
import { useState } from "react";
import { ActionTimeline } from "@/components/action-timeline";
import { stateLabel, staffCanApprove, stateTone } from "@/lib/actions";
import type { Role } from "@/lib/api";
import { dollars, type ApprovalItem } from "@/lib/support";

const TONE = {
  good: "border-green-600", bad: "border-red-600", warn: "border-amber-500",
  wait: "border-slate-200",
};
const when = (value: string | null) => (value ? new Date(value).toLocaleString() : "—");

export function ApprovalCard({ item, role, busy, decide, history }: {
  item: ApprovalItem;
  role: Role;
  busy: boolean;
  decide: (verb: "approve" | "reject", note?: string) => void;
  history: () => void;
}) {
  const [note, setNote] = useState("");
  const a = item.action;
  const rows: [string, string][] = [
    ["Customer", `${item.customer_name ?? "Unknown"} (${item.customer_email ?? "no email"})`],
    ["Order", item.order_ref ?? "—"],
    ["Customer confirmation", a.confirmed_at ? `Confirmed ${when(a.confirmed_at)}` : "Not yet"],
    ["Why approval is needed", item.requirement],
    ["Execution", stateLabel(a)],
  ];
  if (item.approver_name) rows.push(["Approved by", `${item.approver_name}, ${when(item.decided_at)}`]);
  if (item.rejected_by_name) {
    rows.push(["Rejected by", `${item.rejected_by_name}, ${when(item.decided_at)}`]);
    rows.push(["Rejection reason (staff only)", item.decision_note ?? "None given"]);
  }
  if (a.result?.verified) rows.push(["Verified reference (SANDBOX)", a.result.resource_ref ?? "—"]);
  if (item.photo_evidence) rows.push(["Damage photo", item.photo_evidence]);

  return (
    <article className={`card border-l-4 text-sm ${TONE[stateTone(a.state)]}`}>
      <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">
        Sandbox · {a.type.replaceAll("_", " ")}
      </p>
      <div className="mt-1 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-display text-2xl first-letter:uppercase">{a.summary}</h2>
        <span className="font-display text-3xl">{dollars(item.amount_cents, item.currency)}</span>
      </div>
      <ActionTimeline action={a} layout="horizontal" />
      <dl className="mt-3 grid gap-x-3 gap-y-1 sm:grid-cols-[13rem_1fr]">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-slate-600">{label}</dt>
            <dd className="break-words">{value}</dd>
          </div>
        ))}
      </dl>
      <details className="mt-2">
        <summary className="cursor-pointer">
          Eligibility checks ({item.checks.filter((c) => c.passed).length}/{item.checks.length}{" "}
          passed)
        </summary>
        <ul className="mt-1 text-xs">
          {item.checks.map((c) => (
            <li key={c.check_name}>
              {c.passed ? "✓ Passed" : "✗ Failed"}: {c.check_name.replaceAll("_", " ")} ({c.stage})
            </li>
          ))}
        </ul>
      </details>
      <p className="mt-2 break-all text-xs text-slate-600">
        You decide on exactly these parameters (hash {a.params_hash.slice(0, 16)}…).
      </p>
      {staffCanApprove(a, role) && (
        <div className="mt-2 space-y-2">
          <label className="block text-xs text-slate-600">
            Rejection reason (optional, staff only)
            <input className="input mt-1" maxLength={300} value={note}
              onChange={(e) => setNote(e.target.value)} />
          </label>
          <div className="flex gap-2">
            <button type="button" className="btn" disabled={busy}
              onClick={() => decide("approve")}>Approve</button>
            <button type="button" className="btn-secondary" disabled={busy}
              onClick={() => decide("reject", note.trim() || undefined)}>Reject</button>
          </div>
        </div>
      )}
      {a.state === "awaiting_approval" && !staffCanApprove(a, role) && (
        <p className="mt-2 text-xs text-slate-600">Only a manager or admin can decide.</p>
      )}
      <div className="mt-2 flex gap-3">
        <Link className="text-indigo-700 underline" href={`/inbox?c=${a.conversation_id}`}>
          Open conversation
        </Link>
        <button type="button" className="text-indigo-700 underline" onClick={history}>
          Audit history
        </button>
      </div>
    </article>
  );
}
