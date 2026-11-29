// Real-time human handoff in two separate browser contexts (customer widget on the demo storefront,
// staff inbox as a support specialist). No page is reloaded after the conversation starts.
import { expect, test } from "@playwright/test";
import { staffPage, STORE } from "./support";

const SHOTS = process.env.E2E_SCREENSHOTS; // optional: save evidence screenshots
const shot = async (page: import("@playwright/test").Page, name: string) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` }); };

test("customer asks for a person; specialist takes over and chats both ways without refreshing", async ({ page, browser }) => {
  const staff = await staffPage(browser, "operator@acme.example");
  const marker = `handoff-${Date.now()}`;
  await page.goto(STORE);
  const widget = page.frameLocator("#escalyn-widget-frame");
  await widget.getByRole("button", { name: /Open chat/ }).click();
  await expect(widget.getByRole("heading", { name: "How can we help you today?" })).toBeVisible();
  const box = widget.getByRole("textbox", { name: "Your message" });
  const log = widget.getByRole("log", { name: "Conversation" });
  const say = async (text: string) => {
    await box.fill(text);
    await expect(widget.getByRole("button", { name: "Send", exact: true })).toBeEnabled({ timeout: 60_000 });
    await box.press("Enter");
    await expect(log.getByText(text, { exact: true }).last()).toBeVisible();
    await expect(widget.getByText("Sending…")).toHaveCount(0);
  };
  // The shortcut only prepares a request; nothing is connected until the customer presses the button.
  await expect.poll(async () => (await page.locator("#escalyn-widget-frame").boundingBox())?.width).toBe(400);
  await widget.getByRole("button", { name: /Talk to our team/ }).click();
  await expect(widget.getByText("Connect with a support specialist?")).toBeVisible();
  await shot(page, "handoff-1-customer-confirm");
  await widget.getByRole("button", { name: "Request a support specialist" }).click();
  await expect(widget.getByText("Waiting for a support specialist").first()).toBeVisible({ timeout: 30_000 }); // honest: nobody has joined yet
  await say(`Hello ${marker}`); // the conversation is human-owned, so no AI turn is started
  await shot(page, "handoff-2-customer-waiting");

  await staff.goto("http://localhost:3000/inbox");
  await staff.getByLabel("Search customer or message").fill(marker);
  await staff.getByRole("list", { name: "Conversations" }).getByRole("button").first().click();
  await expect(staff.getByRole("button", { name: "Take over" })).toBeVisible();
  await shot(staff, "handoff-3-staff-inbox-escalated");
  await staff.getByRole("button", { name: "Take over" }).click();

  const reply = `Hi, a specialist here ${marker}`;
  await staff.getByRole("textbox", { name: /Reply to customer/ }).fill(reply);
  await staff.getByRole("button", { name: "Send reply" }).click();
  await expect(log.getByText(reply)).toBeVisible({ timeout: 30_000 });
  await expect(widget.getByText("You're with our support team")).toBeVisible(); // only now that a person has written
  await shot(page, "handoff-4-customer-human-reply");

  expect(await log.getByText("AI assistant").count(), "no AI turn was started in this conversation").toBe(0);
  await say(`Thanks ${marker}`);
  await expect(staff.getByRole("log", { name: "Messages" }).getByText(`Thanks ${marker}`)).toBeVisible({ timeout: 30_000 });
  await staff.waitForTimeout(2500);
  expect(await log.getByText("AI assistant").count(), "the AI must not answer while a person owns the conversation").toBe(0);
  await shot(staff, "handoff-5-staff-sees-customer-reply");
});
