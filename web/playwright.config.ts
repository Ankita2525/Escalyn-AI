import { defineConfig } from "@playwright/test";

// Runs against an ALREADY RUNNING stack (`make up`). It changes sandbox data: run
// `make sandbox-reset` first. Uses the Chrome already installed on the machine.
export default defineConfig({
  testDir: "./e2e",
  timeout: 240_000,
  expect: { timeout: 60_000 }, // a real model can take a while
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    channel: process.env.E2E_BROWSER_CHANNEL ?? "chrome",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    viewport: { width: 1280, height: 860 },
  },
});
