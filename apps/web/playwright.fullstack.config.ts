import { randomBytes } from "node:crypto";
import { defineConfig } from "@playwright/test";

// Full-stack journey: the real API (in-memory, fake models, tests/e2e_server/serve.py) behind Vite.
// The admin password is random per run and lives only in this process tree's environment.
// Workers re-load this file, so an already generated value is kept instead of replaced.
process.env.E2E_ADMIN_PASSWORD ??= randomBytes(24).toString("base64url");
const password = process.env.E2E_ADMIN_PASSWORD;

// E2E_CHANNEL=bundled (CI) uses the Chromium installed by Playwright; the default is the installed Chrome.
const channel =
  process.env.E2E_CHANNEL === "bundled" ? undefined : (process.env.E2E_CHANNEL ?? "chrome");

export default defineConfig({
  testDir: "e2e-full",
  testMatch: "**/*.e2e.ts",
  workers: 1,
  retries: 0,
  reporter: "list",
  use: {
    // "localhost" lets Chromium keep the Secure refresh cookie over plain http.
    baseURL: "http://localhost:5175",
    channel,
    locale: "en-US",
    trace: "off",
  },
  webServer: [
    {
      command:
        "uv run python ../../tests/e2e_server/serve.py --port 8765 --embed-delay-ms 250 --batch-size 4",
      url: "http://127.0.0.1:8765/health",
      reuseExistingServer: false,
      timeout: 120_000,
      env: { E2E_ADMIN_PASSWORD: password },
    },
    {
      command: "npm run dev -- --port 5175 --strictPort --host 127.0.0.1",
      url: "http://127.0.0.1:5175",
      reuseExistingServer: false,
      timeout: 120_000,
      env: { API_PROXY_TARGET: "http://127.0.0.1:8765" },
    },
  ],
});
