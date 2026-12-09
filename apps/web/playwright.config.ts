import { defineConfig } from "@playwright/test";

// E2E tests run against the Vite dev server with every /api and /health call stubbed
// in the browser (see e2e/stubs.ts). They use the installed Chrome; no browser download.
export default defineConfig({
  testDir: "e2e",
  testMatch: "**/*.e2e.ts",
  workers: 2,
  retries: 0,
  reporter: "list",
  use: {
    baseURL: "http://127.0.0.1:5174",
    channel: process.env.E2E_CHANNEL ?? "chrome",
    locale: "en-US",
    trace: "on-first-retry",
  },
  webServer: {
    command: "npm run dev -- --port 5174 --strictPort --host 127.0.0.1",
    url: "http://127.0.0.1:5174",
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
