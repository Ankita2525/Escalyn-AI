// Real browser, real API, real database, real sandbox. Nothing is mocked here.
// Three isolated browser contexts: the shopper, a manager and an operator.
import { expect, test, type Page } from "@playwright/test";
import { APP, STORE, staffPage } from "./support";

const API = "http://localhost:8000/api/v1";
const SHOTS = process.env.E2E_SCREENSHOTS;

const shot = async (page: Page, name: string) => {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

test("customer and staff journey in separate browser contexts", async ({ page, browser }) => {
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => {
    if (/Content Security Policy|frame-ancestors/i.test(m.text())) problems.push(m.text());
  });

  const manager = await staffPage(browser, "manager@acme.example");
  const operator = await staffPage(browser, "operator@acme.example");
  const marker = `e2e-${Date.now()}`;

  // 1. The shopper opens Acme Store and the embedded widget.
  await page.goto(STORE);
  const widget = page.frameLocator("#escalyn-widget-frame");
  const log = widget.getByRole("log", { name: "Conversation" });
  const box = widget.getByRole("textbox", { name: "Your message" });
  const say = async (text: string) => {
    await box.fill(text);
    // The composer is locked while a turn is running; Enter would not send.
    await expect(widget.getByRole("button", { name: "Send", exact: true })).toBeEnabled({
      timeout: 60_000,
    });
    // Listen before pressing Enter, so a fast response cannot be missed.
    const posted = page.waitForResponse(
      (res) =>
        res.request().method() === "POST" &&
        /\/api\/v1\/public\/conversations\/[^/]+\/messages$/.test(res.url()),
    );
    await box.press("Enter");
    expect((await posted).status(), `POST /messages for "${text}"`).toBe(201);
    await expect(log.getByText(text, { exact: true }).last()).toBeVisible();
    await expect(widget.getByText("Sending…")).toHaveCount(0);
  };
  await widget.getByRole("button", { name: /Open chat/ }).click();
  await expect(box).toBeFocused();

  // 2-3. Policy question, grounded answer with a source.
  await say("What is the return window?");
  await expect(log.getByText(/30 days/).first()).toBeVisible();
  await expect(log.getByText(/\d? ?sources?$/).first()).toBeVisible();
  await expect(log.getByText("AI assistant").first()).toBeVisible();
  await shot(page, "01-grounded-answer");

  // 4-5. Tracking needs verification; the code comes from the staff-only sandbox inbox.
  await say("Where is my order #A-1003?");
  await widget.getByRole("button", { name: "Verify identity" }).click();
  await widget.getByLabel("Email address").fill("alice@example.com");
  await widget.getByRole("button", { name: "Send code" }).click();
  await expect(widget.getByText(/no real email is sent/)).toBeVisible();
  await manager.goto(`${APP}/sandbox-inbox`);
  // Client-side session lives in sessionStorage, so a same-tab navigation keeps it.
  const mail = manager.getByRole("listitem").filter({ hasText: "alice@example.com" }).first();
  await expect(mail).toBeVisible();
  const code = /\b\d{6}\b/.exec(await mail.innerText())![0];
  await widget.getByLabel("6-digit code").fill(code);
  await widget.getByRole("button", { name: "Verify", exact: true }).click();
  await expect(widget.getByText("Verified as Alice", { exact: false })).toBeVisible();
  await say("Where is my order #A-1003?");
  await expect(log.getByText(/shipped/i).last()).toBeVisible();

  // 6-7. A refund above the threshold: confirm, then wait for a manager.
  await say("The standing desk on order #A-1005 arrived damaged, please refund it");
  const request = widget.getByRole("article").first();
  await expect(request).toContainText("Waiting for your confirmation");
  await expect(request).toContainText("no photo is collected or checked");
  await box.evaluate((el) => {
    (el.ownerDocument.defaultView as unknown as { e2eMarker: string }).e2eMarker = "same-page";
  });
  await request.getByRole("button", { name: "Confirm" }).click();
  await expect(request).toContainText("Waiting for a manager to approve");
  await shot(page, "02-awaiting-approval");

  // 8-9. The manager approves in the dashboard; the verified result reaches the widget.
  await manager.getByRole("link", { name: /Approvals/ }).first().click();
  const card = manager.getByRole("article").filter({ hasText: "A-1005" }).first();
  await expect(card).toContainText("$249.00");
  await expect(card).toContainText("alice@example.com");
  await shot(manager, "03-approval-queue");
  await card.getByRole("button", { name: "Approve" }).click();
  await expect(request).toContainText(/Completed and verified\. Reference RF-/);
  await expect(log.getByText(/RF-[0-9A-F]+/).first()).toBeVisible();
  await shot(page, "04-verified-in-widget");

  // 10. The shopper asks for a person.
  await say(`I want to talk to a human ${marker}`);
  // The widget now says only what the record supports: the conversation is with the support team's queue.
  await expect(widget.getByText("Waiting for a support specialist").first()).toBeVisible();

  // 11. The operator takes over from the inbox.
  await operator.getByRole("link", { name: "Inbox" }).click();
  await operator.getByLabel("Search customer or message").fill(marker);
  await operator.getByRole("list", { name: "Conversations" }).getByRole("button").first().click();
  await operator.getByRole("button", { name: "Take over" }).click();
  const replyBox = operator.getByRole("textbox", { name: /Reply to customer/ });
  await expect(replyBox).toBeEnabled();

  // Internal note and copilot stay on the staff side.
  await operator.getByRole("textbox", { name: "New internal note" }).fill(`NOTE-${marker}`);
  await operator.getByRole("button", { name: "Add note" }).click();
  await expect(operator.getByText(`NOTE-${marker}`)).toBeVisible();
  const copilot = operator.getByRole("region", { name: "Copilot" });
  await copilot.getByRole("button", { name: "Suggest" }).click();
  await expect(copilot.getByText("Summary:")).toBeVisible();
  await shot(operator, "05-operator-inbox");

  // A customer message appears for the operator without reloading.
  await say(`Are you there? ${marker}`);
  await expect(
    operator.getByRole("log", { name: "Messages" }).getByText(`Are you there? ${marker}`),
  ).toBeVisible();

  // 12-13. The operator replies; the shopper receives it without refreshing.
  const hello = `Hello, a person here. ${marker}`;
  await replyBox.fill(hello);
  await operator.getByRole("button", { name: "Send reply" }).click();
  await expect(log.getByText(hello)).toBeVisible();
  await expect(log.getByText("Support agent (a person)").last()).toBeVisible();
  await expect(log).not.toContainText(`NOTE-${marker}`);
  expect(
    await box.evaluate(
      (el) => (el.ownerDocument.defaultView as unknown as { e2eMarker?: string }).e2eMarker,
    ),
  ).toBe("same-page");
  await shot(page, "06-human-reply");

  // 14. Release to the AI, which answers again.
  await operator.getByRole("button", { name: "Release to AI" }).click();
  await expect(widget.getByText("Powered by Escalyn AI · Sandbox demo")).toBeVisible(); // header text moved to the sandbox footer
  const answers = log.getByText("AI assistant", { exact: true });
  const before = await answers.count();
  await say("What is the return window?");
  await expect(answers).toHaveCount(before + 1);
  await expect(log.locator("ol > li").last()).toContainText("30 days");

  // The session and history survive a reload of the store page.
  await page.reload();
  await widget.getByRole("button", { name: /Open chat/ }).click();
  await expect(log.getByText(hello)).toBeVisible();
  await expect(widget.getByText("Verified: Alice Demo")).toBeVisible(); // the footer chip (wording changed with the new design)

  // Keyboard: Escape closes and focus returns to the launcher.
  await box.press("Escape");
  await expect(widget.getByRole("button", { name: /Open chat/ })).toBeFocused();

  // Mobile: the open widget fills a narrow screen. Opened here with the keyboard; pointer
  // activation has its own test (mobile-pointer.spec.ts), so neither hides a failure of the other.
  const frame = page.locator("#escalyn-widget-frame");
  const frameWidth = async () => (await frame.boundingBox())?.width;
  await expect.poll(frameWidth).toBe(200); // the closed launcher is the "Need help?" pill
  await page.setViewportSize({ width: 390, height: 760 });
  await expect
    .poll(() => page.evaluate(() => window.matchMedia("(max-width: 480px)").matches))
    .toBe(true);
  await page.bringToFront();
  const launcher = widget.getByRole("button", { name: /Open chat/ });
  await launcher.focus();
  await expect(launcher).toBeFocused();
  await launcher.press("Enter");
  await expect(launcher).toHaveCount(0);
  await expect(widget.getByRole("dialog")).toBeVisible();
  await expect.poll(frameWidth).toBe(390);
  await shot(page, "07-mobile");

  // "End chat" revokes the session and clears the widget.
  await widget.getByRole("button", { name: "End chat" }).click();
  await expect(log.getByText(hello)).toHaveCount(0);
  // Analytics comes from the records this journey just created. Operators get no link.
  await expect(operator.getByRole("link", { name: "Analytics" })).toHaveCount(0);
  manager.on("pageerror", (e) => problems.push(String(e)));
  await manager.getByRole("link", { name: "Analytics" }).click();
  const totals = manager.getByRole("region", { name: "Conversations", exact: true });
  await expect(totals).toContainText("With a customer message");
  await expect(manager.getByRole("region", { name: "Business actions" })).toContainText(
    /Manager approvals \([1-9]\d* requested\)/,
  );
  // Holds for a mock or a real model, with or without published evaluation runs.
  await expect(manager.getByRole("table", { name: /Models, tokens and response time/ })).toBeVisible();
  await expect(
    manager.getByRole("region", { name: /Evaluation results .*not customer activity/ }),
  ).toBeVisible();
  await manager.getByLabel("Period").selectOption("all");
  await expect(totals).toContainText("With a customer message");
  await shot(manager, "08-analytics");
  expect(problems).toEqual([]);
});

test("framing is refused everywhere except allowlisted origins", async ({ page, request }) => {
  const widget = await request.get(`${APP}/widget/wk_demo_acme`);
  expect(widget.headers()["content-security-policy"]).toContain(
    "frame-ancestors http://127.0.0.1:3000;",
  );
  expect(widget.headers()["x-frame-options"]).toBeUndefined();
  const closed = await request.get(`${APP}/widget/wk_demo_globex`);
  expect(closed.headers()["content-security-policy"]).toContain("frame-ancestors 'none'");
  for (const path of ["/login", "/inbox", "/approvals", "/sandbox-inbox", "/analytics"]) {
    const res = await request.get(`${APP}${path}`);
    expect(res.headers()["x-frame-options"], path).toBe("DENY");
    expect(res.headers()["content-security-policy"], path).toContain("frame-ancestors 'none'");
  }
  expect((await request.get(`${API}/sandbox/outbox`)).status()).toBe(401);

  // The browser itself blocks a tenant that has not allowed this origin.
  const refused: string[] = [];
  page.on("console", (m) => refused.push(m.text()));
  await page.goto(STORE);
  await page.evaluate((app) => {
    const frame = document.createElement("iframe");
    frame.src = `${app}/widget/wk_demo_globex`;
    document.body.appendChild(frame);
  }, APP);
  await expect.poll(() => refused.join("\n")).toMatch(/frame-ancestors/i);
});
