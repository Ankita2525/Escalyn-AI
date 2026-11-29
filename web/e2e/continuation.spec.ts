// Post-verification continuity through the real backend (Bob, whose codes are separate from Alice's),
// plus the cross-customer authorization boundary.
import { expect, test } from "@playwright/test";
import { staffPage, STORE } from "./support";

const SHOTS = process.env.E2E_SCREENSHOTS; // optional: save evidence screenshots
const shot = async (page: import("@playwright/test").Page, name: string) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` }); };

test("verification continues the original question once; another customer's order stays denied", async ({ page, browser }) => {
  const manager = await staffPage(browser, "manager@acme.example");
  await page.goto(STORE);
  const widget = page.frameLocator("#escalyn-widget-frame");
  await widget.getByRole("button", { name: /Open chat/ }).click();
  const box = widget.getByRole("textbox", { name: "Your message" });
  const log = widget.getByRole("log", { name: "Conversation" });
  const say = async (text: string) => {
    await box.fill(text);
    await expect(widget.getByRole("button", { name: "Send", exact: true })).toBeEnabled({ timeout: 60_000 });
    await box.press("Enter");
    await expect(widget.getByText("Sending…")).toHaveCount(0, { timeout: 60_000 });
  };
  // Wait for the frame to finish growing to its open size before clicking inside it.
  await expect.poll(async () => (await page.locator("#escalyn-widget-frame").boundingBox())?.width).toBe(400);
  // Shortcuts only prepare the box.
  await widget.getByRole("button", { name: /Track my order/ }).click();
  await expect(box).toHaveValue("Where is my order #");
  await expect(log.getByRole("listitem")).toHaveCount(0);

  await say("Where is my order #A-2002?");
  await expect(log.getByText(/Please verify your identity first/)).toBeVisible({ timeout: 60_000 });
  await expect(widget.getByText("Identity verified successfully")).toHaveCount(0); // never before the backend says so
  await shot(page, "continuity-1-verification-required");

  await widget.getByRole("button", { name: "Verify identity" }).click();
  await widget.getByLabel("Email address").fill("bob@example.com");
  await widget.getByRole("button", { name: "Send code" }).click();
  await manager.goto("http://localhost:3000/sandbox-inbox");
  const mail = manager.getByRole("listitem").filter({ hasText: "bob@example.com" }).first();
  await expect(mail).toBeVisible();
  const code = /\b\d{6}\b/.exec(await mail.innerText())![0];
  await widget.getByLabel("6-digit code").fill(code);
  await widget.getByRole("button", { name: "Verify", exact: true }).click();

  await expect(widget.getByText("Identity verified successfully")).toBeVisible({ timeout: 30_000 });
  await expect(widget.getByText("Verified as Bob Demo")).toBeVisible();
  await shot(page, "continuity-2-verified-continue");
  const posted: string[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && /\/conversations\/[^/]+\/messages$/.test(r.url())) posted.push(r.url()); });
  const cont = widget.getByRole("button", { name: "Continue checking my order" });
  await cont.dblclick(); // a repeated click must not submit twice
  await expect(log.getByText(/A-2002/).last()).toBeVisible({ timeout: 60_000 });
  await expect(log.getByText(/processing/i).last()).toBeVisible();
  expect(posted, "exactly one message submission for a double click").toHaveLength(1);
  await shot(page, "continuity-3-authorized-order-reply");
  await expect(widget.getByRole("button", { name: "Continue checking my order" })).toHaveCount(0);

  // Bob cannot reach Alice's order A-1003 (a shipped keyboard).
  await say("Where is my order #A-1003?");
  await expect(log.getByText(/couldn.t find|not found|no order/i).last()).toBeVisible({ timeout: 60_000 });
  await expect(log.getByText(/keyboard|shipped/i)).toHaveCount(0);
});
