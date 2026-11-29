// Shared by the E2E specs.
import type { Browser, Page } from "@playwright/test";

export const APP = "http://localhost:3000";
export const STORE = "http://127.0.0.1:3000/store"; // a different origin from the widget

/** Pick a seeded identity on the role-selection login. The three Acme roles are cards; the other
 * identities (Globex, new organization) are inside "Other demo identities". Same sign-in endpoint. */
export async function chooseIdentity(page: Page, email: string): Promise<void> {
  const title: Record<string, string> = {
    "admin@acme.example": "Administrator", "manager@acme.example": "Support manager", "operator@acme.example": "Support specialist",
    "admin@globex.example": "Globex administrator", "founder@new.example": "Founder, new organization",
  };
  if (!["admin@acme.example", "manager@acme.example", "operator@acme.example"].includes(email)) {
    await page.getByText(/Other demo identities/).click();
  }
  await page.getByRole("radio", { name: new RegExp(`^${title[email]}`) }).click();
  await page.getByText(email, { exact: true }).waitFor();
}

export async function staffPage(browser: Browser, email: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto(`${APP}/login`);
  await chooseIdentity(page, email);
  await page.getByRole("button", { name: "Enter workspace" }).click();
  await page.waitForURL("**/overview");
  return page;
}
