import { describe, expect, it } from "vitest";
import {
  allowed, draftToReply, installSnippet, ownerLabel, parseOrigins, replyBlocker, type InboxItem,
} from "../lib/support";

const item = (patch: Partial<InboxItem> = {}): InboxItem => ({
  id: "c", status: "escalated", owner_type: "human", owner_user_id: "me", owner_name: "Me",
  priority: "normal", last_message_at: "", customer_name: null, customer_email: null,
  verified: false, last_message: null, last_message_role: null, unread: 0, pending_approvals: 0,
  problem_actions: 0, ...patch,
});

describe("inbox controls", () => {
  it("lets only the assigned person reply", () => {
    expect(replyBlocker(item(), "me")).toBe("");
    expect(replyBlocker(item({ owner_type: "ai", owner_user_id: null }), "me")).toMatch(/AI owns/);
    expect(replyBlocker(item({ owner_user_id: null }), "me")).toMatch(/claimed/);
    expect(replyBlocker(item({ owner_user_id: "x", owner_name: "Xi" }), "me")).toMatch(/Xi/);
    expect(replyBlocker(item({ status: "resolved" }), "me")).toMatch(/Reopen/);
  });

  it("offers operators only their own work and nothing on resolved chats but reopen", () => {
    const other = item({ owner_user_id: "x" });
    expect(allowed(other, "me", "operator")).toMatchObject(
      { takeover: false, release: false, resolve: false, assignOthers: false },
    );
    expect(allowed(other, "me", "manager")).toMatchObject({ release: true, assignOthers: true });
    expect(allowed(item({ status: "resolved" }), "me", "admin")).toEqual(
      { takeover: false, release: false, resolve: false, reopen: true, assignOthers: false },
    );
    expect(ownerLabel(item({ owner_name: null }))).toBe("Waiting for a person");
  });

  it("strips citation markers before a draft becomes a person's reply", () => {
    expect(draftToReply("Returns take 30 days. [1] Keep the box. [2]")).toBe(
      "Returns take 30 days. Keep the box.",
    );
  });

  it("builds the install snippet and parses origins", () => {
    expect(installSnippet("http://localhost:3000", "wk_x")).toBe(
      '<script src="http://localhost:3000/embed.js" data-widget-key="wk_x" async></script>',
    );
    expect(parseOrigins(" https://a.com,\n https://b.com  \n")).toEqual(
      ["https://a.com", "https://b.com"],
    );
  });
});
