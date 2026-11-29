// Real browser, running stack. No chat turn, so no model call with either provider.
import { expect, test } from "@playwright/test";
import { STORE } from "./support";

const API = "http://localhost:8000/api/v1";

test("the widget states simulated answers exactly when the API runs the mock", async ({ page, request }) => {
  const config = await request.get(`${API}/public/widget/wk_demo_acme/config`);
  expect(config.ok()).toBe(true);
  const { simulated } = (await config.json()) as { simulated: boolean };
  expect(typeof simulated).toBe("boolean");

  await page.goto(STORE);
  const widget = page.frameLocator("#escalyn-widget-frame");
  await widget.getByRole("button", { name: /Open chat/ }).click();
  await expect(widget.getByRole("dialog")).toBeVisible();
  // The header and the sandbox footer are unchanged in both modes.
  await expect(widget.getByText("AI-powered assistance")).toBeVisible();
  await expect(widget.getByText("Powered by Escalyn AI · Sandbox demo")).toBeVisible();
  const notice = widget.getByRole("note").filter({ hasText: "Simulated answers" });
  if (simulated) {
    await expect(notice).toBeVisible();
    await expect(notice).toContainText("not a real AI model");
  } else {
    await expect(notice).toHaveCount(0);
  }
});
