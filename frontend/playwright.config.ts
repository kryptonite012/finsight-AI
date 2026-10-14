import { defineConfig } from "@playwright/test";

/**
 * End-to-end tests. Requires the backend (with worker) and frontend running, e.g.:
 *   scripts/bootstrap.sh && (cd backend && .venv/bin/uvicorn app.main:app) & (cd frontend && npm run dev)
 * Tests use only the bundled synthetic demo data — no third-party APIs.
 */
export default defineConfig({
  testDir: "../tests/e2e",
  timeout: 240_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173",
    trace: "retain-on-failure",
    viewport: { width: 1440, height: 900 },
    launchOptions: process.env.PLAYWRIGHT_CHROMIUM_PATH ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_PATH } : {},
  },
});
