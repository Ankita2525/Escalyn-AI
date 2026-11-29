// Real browser against the running stack. Opens and closes the widget only; no chat turn.
import { expect, test } from "@playwright/test";
import { STORE, staffPage } from "./support";

/** Phase 5 report from a Mac: on the narrow layout, an automated mouse click on the closed
 * launcher did nothing (manual clicks worked). This test stays strict and, if it fails,
 * records which document got the events.
 *
 * Cause (reproduced on macOS, Chrome 158, Playwright 1.65): in HEADLESS Chrome on macOS,
 * after an emulated viewport change (setViewportSize), clicks over a cross-origin
 * (out-of-process) iframe are dispatched to the parent document with target IFRAME and never
 * reach the frame. A bare page with a plain cross-origin iframe and no Escalyn code fails the
 * same way. Headed Chrome, a real window resize, or a page that starts narrow all deliver the
 * click to the frame. So on macOS this one test runs headed; the click, the resize and every
 * assertion are unchanged. Linux stays headless (it passed there).
 * --hide-scrollbars is what Playwright passes in headless mode. Without it, headed macOS Chrome
 * may draw a 15 px classic scrollbar (depending on mouse or trackpad), and the open frame
 * measures 375 instead of 390. Phones use overlay scrollbars, as headless does. */
test.use({
  headless: process.platform !== "darwin",
  launchOptions: { args: ["--hide-scrollbars"] },
});

test("mobile pointer activation reopens the widget", async ({ page, browser }, info) => {
  await staffPage(browser, "manager@acme.example"); // same background pages as the journey
  await staffPage(browser, "operator@acme.example");
  await page.goto(STORE);
  const widget = page.frameLocator("#escalyn-widget-frame");
  const frame = page.locator("#escalyn-widget-frame");
  const frameWidth = async () => (await frame.boundingBox())?.width;
  const launcher = widget.getByRole("button", { name: /Open chat/ });

  await launcher.click();
  await widget.getByRole("textbox", { name: "Your message" }).press("Escape");
  await expect.poll(frameWidth).toBe(200); // the closed launcher is now a "Need help?" pill
  await page.setViewportSize({ width: 390, height: 760 });
  await expect
    .poll(() => page.evaluate(() => window.matchMedia("(max-width: 480px)").matches))
    .toBe(true);

  const seen: string[] = [];
  page.on("console", (m) => {
    if (m.text().startsWith("pointer-probe")) seen.push(m.text());
  });
  const record = (where: string) => {
    for (const type of ["pointerdown", "pointerup", "click"]) {
      window.addEventListener(
        type,
        (e) => console.log(`pointer-probe ${where} ${type} ${(e.target as Element).tagName}`),
        true,
      );
    }
  };
  await page.evaluate(record, "store-page");
  await launcher.evaluate(
    (_, source) => new Function("where", `(${source})(where)`)("widget-frame"),
    record.toString(),
  );

  try {
    await launcher.click();
    await expect(widget.getByRole("dialog")).toBeVisible({ timeout: 5000 });
    await expect.poll(frameWidth).toBe(390);
  } finally {
    await info.attach("pointer-events", {
      body: JSON.stringify(
        { seen, frame: await frame.boundingBox(), launcher: await launcher.count() },
        null,
        2,
      ),
      contentType: "application/json",
    });
    console.log(seen.join("\n") || "pointer-probe: no events reached either document");
  }
});
