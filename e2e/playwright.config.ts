/**
 * playwright.config.ts: runs the golden-path smoke test against the API (mock backend, a
 * temporary data directory) and the Vite dev server, both started here.
 * Serves: the whole golden path (plan section 5) through the real UI.
 * Connects: `make e2e`; CI can run it the same way. Reuses servers already running.
 */
import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dataDir = process.env.NEXUS_E2E_DATA_DIR ?? mkdtempSync(join(tmpdir(), "nexus-e2e-"));

export default defineConfig({
  testDir: ".",
  testMatch: process.env.NEXUS_E2E_SCREENSHOTS ? /screenshots\.spec\.ts/ : /golden-path\.spec\.ts/,
  timeout: 240_000,
  expect: { timeout: 30_000 },
  retries: 0,
  reporter: [["list"]],
  use: { baseURL: "http://localhost:5173", trace: "retain-on-failure" },
  webServer: [
    {
      command: `cd ../backend && NEXUS_BACKEND=mock NEXUS_MOCK_STEP_SECONDS=0.02 NEXUS_LOG_LEVEL=warning NEXUS_DATA_DIR=${dataDir} uv run --no-sync uvicorn nexus.main:app --host 127.0.0.1 --port 8000`,
      url: "http://127.0.0.1:8000/api/v1/health",
      reuseExistingServer: true,
      timeout: 240_000,
    },
    {
      command: "cd ../frontend && npm run dev",
      url: "http://localhost:5173",
      reuseExistingServer: true,
      timeout: 240_000,
    },
  ],
});
