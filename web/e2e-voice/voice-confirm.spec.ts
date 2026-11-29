// Voice journey, part 2 (fake microphone plays "Yes, I confirm the refund."), embedded in the
// demo shop, as a verified customer with a refund waiting for confirmation.
import { expect, test } from "@playwright/test";
import { staffPage } from "../e2e/support";
import { fakeMic, setVoice, speak } from "./support";

test.use(fakeMic("confirm"));
test.beforeAll(async ({ request }) => setVoice(request, true));
test.afterAll(async ({ request }) => setVoice(request, false));

test("a spoken yes never confirms a refund; the Confirm tap is still required (embedded iframe)", async ({ page, browser }) => {
  const manager = await staffPage(browser, "manager@acme.example");
  await page.goto("http://127.0.0.1:3000/store");
  const frame = page.locator("#escalyn-widget-frame");
  await expect(frame).toHaveAttribute("allow", "microphone"); // the shop opted in
  const widget = page.frameLocator("#escalyn-widget-frame");
  await widget.getByRole("button", { name: /Open chat/ }).click();
  const box = widget.getByRole("textbox", { name: "Your message" });
  const send = async (text: string) => {
    await box.fill(text);
    await expect(widget.getByRole("button", { name: "Send", exact: true })).toBeEnabled({ timeout: 60_000 });
    await box.press("Enter");
    await expect(widget.getByText("Sending…")).toHaveCount(0, { timeout: 60_000 });
  };
  // Bob, not Alice: the default journey uses Alice's verification codes (5 per email per hour).
  await send("Where is my order #A-2002?"); // starts the chat (verification needs a session)
  await widget.getByRole("button", { name: "Verify identity" }).click();
  await widget.getByLabel("Email address").fill("bob@example.com");
  await widget.getByRole("button", { name: "Send code" }).click();
  await manager.goto("http://localhost:3000/sandbox-inbox");
  const mail = manager.getByRole("listitem").filter({ hasText: "bob@example.com" }).first();
  await expect(mail).toBeVisible();
  const code = /\b\d{6}\b/.exec(await mail.innerText())![0];
  await widget.getByLabel("6-digit code").fill(code);
  await widget.getByRole("button", { name: "Verify", exact: true }).click();
  await expect(widget.getByText("Verified as", { exact: false })).toBeVisible();
  await send("The desk lamp on order #A-2001 arrived damaged, please refund it"); // not A-1005: the default journey uses it
  const card = widget.getByRole("article").first();
  await expect(card).toContainText("Waiting for your confirmation", { timeout: 60_000 });
  try {

  // Speak "Yes, I confirm the refund." inside the embedded widget, and send the transcript.
  const transcript = await speak(widget, 3.0);
  expect(transcript).toMatch(/confirm/i);
  await send(transcript);
  await expect(card).toContainText("Waiting for your confirmation"); // unchanged
  await expect(card.getByRole("button", { name: "Confirm" })).toBeVisible();
  // Account data is never read aloud: the verified order reply has no Listen button.
  const log = widget.getByRole("log", { name: "Conversation" });
  await send("Where is my order #A-2002?");
  const tracking = log.getByRole("listitem").filter({ hasText: /processing/i }).last();
  await expect(tracking).toBeVisible({ timeout: 60_000 });
  await expect(tracking.getByRole("button", { name: "Listen to this reply" })).toHaveCount(0);
  } finally {
    // Clean up even on failure: decline the request with the customer's own control, so no
    // pending request blocks later runs (no money moves either way).
    await card.getByRole("button", { name: "Don't do this" }).click();
    await expect(card).not.toContainText("Waiting for your confirmation");
  }
});
