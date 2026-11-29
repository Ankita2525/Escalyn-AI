// Real browser, running stack. No chat turn and no model call.
import { expect, test } from "@playwright/test";
import { APP, staffPage } from "./support";

const API = "http://localhost:8000/api/v1";

// The page shows a one-time secret: never keep screenshots, videos or traces of this test.
test.use({ screenshot: "off", trace: "off", video: "off" });

let created: string | undefined;
test.afterEach(async ({ browser }) => {
  // Revoke whatever this test issued, through the API (audited), even if it failed midway.
  if (!created) return;
  const page = await staffPage(browser, "manager@acme.example");
  const session = await page.evaluate(() => JSON.stringify(sessionStorage));
  const token = Object.values(JSON.parse(session) as Record<string, string>)
    .find((v) => v.split(".").length === 3);
  const me = await page.request.get(`${API}/me`, { headers: { Authorization: `Bearer ${token}` } });
  const tenant = ((await me.json()).memberships as { tenant_id: string; tenant_slug: string }[])
    .find((m) => m.tenant_slug === "acme")!.tenant_id;
  const headers = { Authorization: `Bearer ${token}`, "X-Tenant-Id": tenant };
  const rows = await (await page.request.get(`${API}/mcp/credentials`, { headers })).json();
  for (const row of rows as { id: string; name: string; status: string }[]) {
    if (row.name === created && row.status === "active") {
      await page.request.post(`${API}/mcp/credentials/${row.id}/revoke`, { headers });
    }
  }
  created = undefined;
});

test("MCP credential: shown once, works, and stops working when revoked", async ({ browser, request }) => {
  const manager = await staffPage(browser, "manager@acme.example");
  await manager.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "MCP access" }).click();
  await expect(manager.getByRole("heading", { level: 1, name: "MCP access" })).toBeVisible();

  const name = `e2e-${Date.now()}`;
  created = name;
  await manager.getByLabel("Name").fill(name);
  await manager.getByLabel("Access").selectOption("staff-read");
  await manager.getByRole("button", { name: "Issue credential" }).click();
  const box = manager.getByRole("region", { name: "New credential" });
  await expect(box).toContainText("It will not be shown again");
  const secret = (await box.locator("code").first().innerText()).trim();
  // Dismiss at once: a later failure's page snapshot (error-context) must not hold the secret.
  await box.getByRole("button", { name: "I have saved it" }).click();
  expect(await manager.getByText(secret).count()).toBe(0);
  // Boolean checks only: a failing assertion must never print the secret.
  expect(/^esk_mcp_[A-Za-z0-9_-]{43}$/.test(secret)).toBe(true);

  // The credential works against the API, and only for what it is allowed.
  const auth = { Authorization: `Bearer ${secret}` };
  const me = await request.get(`${API}/mcp/whoami`, { headers: auth });
  expect(me.status()).toBe(200);
  expect((await me.json()).profile).toBe("staff-read");
  expect((await request.get(`${API}/members`, { headers: auth })).status()).toBe(403);

  // Shown once: not present after a reload either.
  await manager.reload();
  const row = manager.getByRole("row").filter({ hasText: name });
  await expect(row).toContainText("active");
  await expect(row).toContainText(secret.slice(0, 12)); // the display prefix only
  expect((await manager.content()).includes(secret)).toBe(false);

  await row.getByRole("button", { name: `Revoke ${name}` }).click();
  await expect(row).toContainText("revoked");
  expect((await request.get(`${API}/mcp/whoami`, { headers: auth })).status()).toBe(401);

  // Operators manage only their own credentials.
  const operator = await staffPage(browser, "operator@acme.example");
  await operator.goto(`${APP}/mcp-access`);
  await expect(operator.getByRole("heading", { level: 2, name: "Your credentials" })).toBeVisible();
  await expect(operator.getByRole("row").filter({ hasText: name })).toHaveCount(0);
});
