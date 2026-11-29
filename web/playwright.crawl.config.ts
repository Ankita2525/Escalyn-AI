import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

// Website ingestion journey (Phase 8B). Needs the LOCAL fixture site: `make crawl-fixture-up`
// (undo with `make up`). Kept apart from the default suite, which needs no fixture.
export default defineConfig({ ...base, testDir: "./e2e-crawl", timeout: 180_000 });
