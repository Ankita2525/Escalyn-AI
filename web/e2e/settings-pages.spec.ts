// Real browser against the running stack. Read-only pages: no chat turn, no model call.
import { expect, test } from "@playwright/test";
import { APP, staffPage } from "./support";

test("integrations and agent settings: real data for managers and admins only", async ({ browser }) => {
  const manager = await staffPage(browser, "manager@acme.example");
  const problems: string[] = [];
  manager.on("pageerror", (e) => problems.push(String(e)));

  await manager.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Integrations" }).click();
  await expect(manager.getByRole("heading", { level: 1, name: "Integrations" })).toBeVisible();
  const commerce = manager.getByRole("region", { name: "Commerce system" });
  // The sandbox service is running, so the live health check must say so, with a latency.
  await expect(commerce.getByText("Reachable")).toBeVisible();
  await expect(commerce.getByText(/Health check answered in \d+ ms\. SANDBOX service\./)).toBeVisible();
  const model = manager.getByRole("region", { name: "Language model" });
  await expect(model.getByText(/Simulated \(mock model\)|Real model configured \(not tested live\)|Credential missing/)).toBeVisible();
  await expect(manager.getByRole("region", { name: "Knowledge index" })).toBeVisible();
  // Failure injection stays admin-only.
  await expect(manager.getByText("Sandbox failure injection is available to admins.")).toBeVisible();
  await expect(manager.getByText("Failure demonstrations (sandbox)")).toHaveCount(0);

  await manager.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Agent settings" }).click();
  await expect(manager.getByRole("heading", { level: 1, name: "Agent settings" })).toBeVisible();
  await expect(manager.locator("main").getByText("Read-only")).toBeVisible(); // the badge
  const policy = manager.getByRole("region", { name: "Business policy (enforced by code)" });
  await expect(policy.getByText("REFUND_APPROVAL_THRESHOLD_CENTS")).toBeVisible();
  await expect(manager.getByRole("textbox")).toHaveCount(0); // nothing to edit
  expect(problems).toEqual([]);

  const admin = await staffPage(browser, "admin@acme.example");
  await admin.goto(`${APP}/integrations`);
  await expect(admin.getByText("Failure demonstrations (sandbox)")).toBeVisible();

  const operator = await staffPage(browser, "operator@acme.example");
  const nav = operator.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Integrations" })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Agent settings" })).toHaveCount(0);
  for (const [path, text] of [["integrations", "Integrations are available to admins and managers."],
    ["agent-settings", "Agent settings are available to admins and managers."]]) {
    await operator.goto(`${APP}/${path}`);
    await expect(operator.getByText(text)).toBeVisible();
    await expect(operator.getByRole("region", { name: "Commerce system" })).toHaveCount(0);
  }
});
