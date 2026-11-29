import { describe, expect, it } from "vitest";
import { canResume, continueLabel, pendingQuestion, VERIFY_PROMPT } from "@/lib/pending";

const m = (role: string, content: string) => ({ role, content });
const prompt = m("ai", `${VERIFY_PROMPT}, using the verification box in this chat.`);

describe("post-verification continuity", () => {
  it("offers the question that triggered the verification prompt", () => {
    expect(pendingQuestion([m("customer", "Where is my order #A-2002?"), prompt])).toBe("Where is my order #A-2002?");
  });
  it("offers nothing without a prompt, or once the customer has spoken again", () => {
    expect(pendingQuestion([m("customer", "hi"), m("ai", "Hello")])).toBeNull();
    expect(pendingQuestion([m("customer", "Where is my order #A-2002?"), prompt, m("customer", "Where is my order #A-2002?")])).toBeNull();
  });
  it("a continued question is not offered again (duplicate-click safe)", () => {
    const thread = [m("customer", "Track A-2002"), prompt, m("customer", "Track A-2002"), m("ai", "[SANDBOX] Order A-2002: status processing.")];
    expect(pendingQuestion(thread)).toBeNull();
  });
  it("only the most recent prompt counts", () => {
    expect(pendingQuestion([m("customer", "old"), prompt, m("customer", "new"), prompt])).toBe("new");
  });
  it("labels order questions specifically", () => {
    expect(continueLabel("Where is my order #A-2002?")).toBe("Continue checking my order");
    expect(continueLabel("What are your opening hours?")).toBe("Continue with my question");
  });
  it("resumes only under the same verified identity", () => {
    const bob = { email: "bob@example.com" };
    expect(canResume(bob, { verified: true, name: "Bob", email: "bob@example.com" })).toBe(true);
    expect(canResume(bob, { verified: true, name: "Alice", email: "alice@example.com" })).toBe(false);
    expect(canResume(bob, { verified: false, name: null, email: null })).toBe(false);
    expect(canResume(null, { verified: true, name: "Bob", email: "bob@example.com" })).toBe(false);
  });
});
