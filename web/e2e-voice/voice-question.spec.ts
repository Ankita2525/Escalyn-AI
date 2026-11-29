// Voice journey, part 1 (fake microphone plays "What is the return window?").
import { expect, test } from "@playwright/test";
import { API, WIDGET, fakeMic, setVoice, speak } from "./support";

test.use(fakeMic("question"));
test.beforeAll(async ({ request }) => setVoice(request, true));
test.afterAll(async ({ request }) => setVoice(request, false));

test("push to talk: transcript is reviewed and edited, never sent by itself; replies can be read aloud", async ({ page }) => {
  const posted: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/conversations\/[^/]+\/messages$/.test(r.url())) posted.push(r.url());
  });
  await page.goto(WIDGET);
  const box = page.getByRole("textbox", { name: "Your message" });

  const transcript = await speak(page, 2.6);
  expect(transcript).toMatch(/return window/i); // real local speech recognition
  await expect(page.getByText("Nothing is sent until you press Send.")).toBeVisible();
  await page.waitForTimeout(1500);
  expect(posted).toEqual([]); // no automatic submission
  await expect(page.getByRole("log", { name: "Conversation" }).getByRole("listitem")).toHaveCount(0);

  // The customer corrects the text, then sends it through the normal message route.
  await box.fill("What is the return window for a damaged item?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const log = page.getByRole("log", { name: "Conversation" });
  await expect(log.getByText("What is the return window for a damaged item?")).toBeVisible();
  expect(posted).toHaveLength(1);
  const reply = log.getByRole("listitem").filter({ hasText: "AI assistant" }).last();
  await expect(reply).toBeVisible({ timeout: 60_000 });

  // Read aloud (real local TTS), then barge in: starting a recording stops playback.
  await reply.getByRole("button", { name: "Listen to this reply" }).click();
  await expect(reply.getByRole("button", { name: "Stop reading this reply" })).toBeVisible({ timeout: 30_000 });
  await reply.getByRole("button", { name: "Pause" }).click();
  await reply.getByRole("button", { name: "Resume" }).click();
  await page.getByRole("button", { name: /Speak your message/ }).click();
  await expect(reply.getByRole("button", { name: "Listen to this reply" })).toBeVisible();
  await expect(page.getByText(/^Recording /)).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByText("Recording discarded.")).toBeVisible();
  expect(posted).toHaveLength(1);
});

test("microphone denied, or speech service down: clear message, typing still works", async ({ browser }) => {
  // SIMULATED denial (the browser's permission is overridden in the page), not a real prompt.
  const context = await browser.newContext();
  await context.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () =>
      Promise.reject(Object.assign(new Error("denied"), { name: "NotAllowedError" }));
    window.localStorage.setItem("escalyn:voice-consent:wk_demo_acme", "yes");
  });
  const page = await context.newPage();
  await page.goto(WIDGET);
  await page.getByRole("button", { name: /Speak your message/ }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Microphone access was blocked" })).toBeVisible();
  // SIMULATED outage of the speech service (the API's 503 is replayed by the test).
  const other = await browser.newContext();
  const page2 = await other.newPage();
  await page2.route("**/voice/transcribe", (route) => route.fulfill({
    status: 503, contentType: "application/json",
    body: JSON.stringify({ detail: "Voice is unavailable right now. Please type your message." }),
  }));
  await page2.goto(WIDGET);
  await page2.evaluate(() => window.localStorage.setItem("escalyn:voice-consent:wk_demo_acme", "yes"));
  await page2.getByRole("button", { name: /Speak your message/ }).click();
  await page2.waitForTimeout(800);
  await page2.getByRole("button", { name: "Stop and transcribe" }).click();
  await expect(page2.getByRole("alert").filter({ hasText: "Voice is unavailable" })).toBeVisible();
  const box = page2.getByRole("textbox", { name: "Your message" });
  await box.fill("What is the return window?");
  await page2.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page2.getByRole("log", { name: "Conversation" }).getByText(/30 days/).first())
    .toBeVisible({ timeout: 60_000 });
  await context.close();
  await other.close();
});

test("headers: the widget may use the microphone, the dashboard may not; fits a phone", async ({ browser, request }) => {
  const widget = await request.get(WIDGET);
  expect(widget.headers()["permissions-policy"]).toContain("microphone=(self)");
  const login = await request.get("http://localhost:3000/login");
  expect(login.headers()["permissions-policy"]).toContain("microphone=()");
  const store = await request.get("http://127.0.0.1:3000/store");
  expect(store.headers()["permissions-policy"]).toContain('microphone=(self "http://localhost:3000")');
  const phone = await browser.newPage({ viewport: { width: 390, height: 844 }, hasTouch: true });
  await phone.goto(WIDGET);
  await expect(phone.getByRole("button", { name: /Speak your message/ })).toBeVisible();
  const overflow = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await phone.close();
  expect((await request.get(`${API}/public/widget/wk_demo_acme/config`)).ok()).toBe(true);
});
