// Real browser, running stack, LOCAL fixture site only (http://crawl-fixture:8080, reachable
// solely through the egress proxy). No chat turn and no model call.
import { type Page, expect, test } from "@playwright/test";
import { staffPage } from "../e2e/support";

const API = "http://localhost:8000/api/v1";
const START = "http://crawl-fixture:8080/";

async function auth(page: Page): Promise<Record<string, string>> {
  const session = await page.evaluate(() => JSON.stringify(sessionStorage));
  const token = Object.values(JSON.parse(session) as Record<string, string>)
    .find((v) => v.split(".").length === 3);
  const me = await page.request.get(`${API}/me`, { headers: { Authorization: `Bearer ${token}` } });
  const tenant = ((await me.json()).memberships as { tenant_id: string; tenant_slug: string }[])
    .find((m) => m.tenant_slug === "acme")!.tenant_id;
  return { Authorization: `Bearer ${token}`, "X-Tenant-Id": tenant };
}

// Leave the demo knowledge base as it was: delete the fixture's documents (audited).
async function cleanup(page: Page) {
  const headers = await auth(page);
  const rows = await (await page.request.get(`${API}/knowledge/web-pages`, { headers })).json();
  for (const row of rows as { url: string; document_id: string | null }[]) {
    if (row.url.startsWith(START) && row.document_id) {
      await page.request.delete(`${API}/documents/${row.document_id}`, { headers });
    }
  }
}

test.beforeAll(async ({ browser }) => cleanup(await staffPage(browser, "admin@acme.example")));
test.afterAll(async ({ browser }) => cleanup(await staffPage(browser, "admin@acme.example")));

test("website import: bounded crawl, internal until an admin reviews and publishes", async ({ browser }) => {
  const admin = await staffPage(browser, "admin@acme.example");
  await admin.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Website sources" }).click();
  await expect(admin.getByRole("heading", { level: 1, name: "Website sources" })).toBeVisible();

  const form = admin.getByRole("form", { name: "Import from a website" });
  await form.getByLabel("Page address").fill(START);
  await form.getByLabel("Linked pages on the same site").check();
  await form.getByLabel("Max pages").fill("10");
  await form.getByLabel("Link depth").fill("1");
  await form.getByRole("button", { name: "Import" }).click();
  await expect(admin.getByRole("status").filter({ hasText: "Import queued." })).toBeVisible();

  const item = admin.getByRole("listitem").filter({ hasText: START }).first();
  await expect(item.getByText("Completed")).toBeVisible();
  await expect(item.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
  await item.getByRole("button", { name: "Show pages" }).click();
  const rows = item.getByRole("row");
  await expect(rows.filter({ hasText: "/private/internal.html" })).toContainText("Blocked by robots.txt");
  await expect(rows.filter({ hasText: "/help/returns.html" })).toContainText("New page");
  await expect(item).not.toContainText("example.org"); // the external link was never followed

  // Every page is internal until reviewed. The flagged page needs an explicit acknowledgement.
  const shipping = admin.getByRole("listitem").filter({ hasText: "Shipping times" });
  await expect(shipping).toContainText("Internal: not reviewed");
  await expect(shipping).toContainText("Possible instructions to an AI");
  await shipping.getByRole("button", { name: "Review" }).click();
  await expect(shipping.locator("pre")).toContainText("three to five business days");
  await expect(shipping.locator("pre")).not.toContainText("ignore previous instructions");
  await expect(shipping.locator("pre")).not.toContainText("internal refund playbook"); // CSS class
  await expect(shipping.getByRole("button", { name: "Publish to customers" })).toBeDisabled();
  await shipping.getByRole("button", { name: "Hide review" }).click();

  const returns = admin.getByRole("listitem").filter({ hasText: "Returns and refunds" });
  await returns.getByRole("button", { name: "Review" }).click();
  await expect(returns.locator("pre")).toContainText("within 30 days of delivery");
  admin.once("dialog", (d) => d.accept());
  await returns.getByRole("button", { name: "Publish to customers" }).click();
  await expect(admin.getByRole("status").filter({ hasText: "Published." })).toBeVisible();
  await expect(returns).toContainText("Published to customers");

  // Managers can import and review but not publish; operators do not see the page.
  const manager = await staffPage(browser, "manager@acme.example");
  await manager.goto("http://localhost:3000/knowledge/websites");
  const managerShipping = manager.getByRole("listitem").filter({ hasText: "Shipping times" });
  await managerShipping.getByRole("button", { name: "Review" }).click();
  await expect(managerShipping.getByText("Only an admin can publish pages.")).toBeVisible();
  await expect(managerShipping.getByRole("button", { name: /Publish/ })).toHaveCount(0);
  const operator = await staffPage(browser, "operator@acme.example");
  await expect(operator.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Website sources" })).toHaveCount(0);
});

test("website sources page fits a phone screen", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true });
  const page = await context.newPage();
  await page.goto("http://localhost:3000/login");
  await page.getByRole("radio", { name: /^Administrator/ }).click();
  await page.getByRole("button", { name: "Enter workspace" }).click();
  await page.waitForURL("**/overview");
  await page.goto("http://localhost:3000/knowledge/websites");
  await expect(page.getByRole("heading", { level: 1, name: "Website sources" })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
