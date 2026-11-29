import { type APIRequestContext, type Page, expect } from "@playwright/test";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));

export const API = "http://localhost:8000/api/v1";
export const WIDGET = "http://localhost:3000/widget/wk_demo_acme";

/** Chrome with a fake microphone that "speaks" one of the synthetic fixture clips. */
export function fakeMic(clip: "question" | "confirm") {
  const file = path.resolve(HERE, "fixtures", `${clip}.wav`);
  return {
    launchOptions: {
      args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
        `--use-file-for-fake-audio-capture=${file}`],
    },
  };
}

async function adminHeaders(request: APIRequestContext): Promise<Record<string, string>> {
  const login = await request.post(`${API}/auth/dev/login`, { data: { email: "admin@acme.example" } });
  const token = (await login.json()).token as string;
  const me = await (await request.get(`${API}/me`, { headers: { Authorization: `Bearer ${token}` } })).json();
  const tenant = (me.memberships as { tenant_id: string; tenant_slug: string }[])
    .find((m) => m.tenant_slug === "acme")!.tenant_id;
  return { Authorization: `Bearer ${token}`, "X-Tenant-Id": tenant };
}

/** Turn voice on or off for Acme through the audited admin API. */
export async function setVoice(request: APIRequestContext, on: boolean): Promise<void> {
  const headers = await adminHeaders(request);
  const current = await (await request.get(`${API}/widget-config`, { headers })).json();
  delete current.widget_public_key;
  const res = await request.put(`${API}/widget-config`, { headers, data: { ...current, voice_enabled: on } });
  expect(res.status()).toBe(200);
}

/** Record with the fake microphone, then stop. Returns the transcript put in the box. */
export async function speak(page: Page | ReturnType<Page["frameLocator"]>, seconds = 4): Promise<string> {
  const speakButton = page.getByRole("button", { name: /Speak your message/ });
  await speakButton.focus();
  await speakButton.press("Enter"); // keyboard operable
  const consent = page.getByRole("dialog", { name: "Allow voice input" });
  const recording = page.getByText(/^Recording \d:\d\d \/ 0:30$/);
  const problem = page.getByRole("alert").filter({ hasText: /microphone|voice/i });
  await expect(consent.or(recording).or(problem).first()).toBeVisible();
  if (await consent.isVisible()) await consent.getByRole("button", { name: "Allow microphone" }).click();
  await expect(problem, "the microphone did not start").toHaveCount(0);
  await expect(recording).toBeVisible();
  await (page as Page).waitForTimeout?.(seconds * 1000);
  if (!(page as Page).waitForTimeout) await new Promise((r) => setTimeout(r, seconds * 1000));
  await page.getByRole("button", { name: "Stop and transcribe" }).click();
  await expect(page.getByText(/Transcript added to the message box|didn't hear any speech/))
    .toBeVisible({ timeout: 60_000 });
  return page.getByRole("textbox", { name: "Your message" }).inputValue();
}
