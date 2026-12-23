import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { configDefaults, defineConfig } from "vitest/config";

// Node side only (never a VITE_* variable): lets the E2E server run on another port.
const apiTarget = process.env.API_PROXY_TARGET ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    // Both read ../../config at the repo root: the strategy-list test (config/techniques.json)
    // and src/flow/steps.ts (config/pipeline_stages.json).
    fs: { allow: [".", "../../config"] },
    proxy: {
      "/api": apiTarget,
      "/health": apiTarget,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    // Playwright specs (e2e/*.e2e.ts) are not vitest tests.
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
});
