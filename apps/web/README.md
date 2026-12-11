# apps/web

React + TypeScript + Vite UI (Arabic RTL and English LTR), styled with Tailwind v4 and shadcn/ui ([ADR-0032](../../docs/decisions/ADR-0032-web-ui-design-system.md)). It has an app shell (top bar, sidebar grouped by pipeline step, language switch, API status, sign-in) and a pipeline flow page at `/flow` that shows the steps from upload to evaluate. Every step page has an inspector drawer that shows only what the API returned: techniques used, models, and usage or "not recorded". Beginner mode (default) adds short explanations; Expert mode shows schema names and raw data. Theme (light, dark, system) and mode are stored in the browser. Pages: documents, chunking, retrieval, pipelines, assistant, tasks, settings, experiments, catalogue and Scout. The UI is not served by Docker yet.

## Prerequisites

- Node.js 26 (active LTS, used in CI) or Node.js 24.15 or later (see `engines` in `package.json`), and npm.

## Scripts (run in `apps/web`)

```bash
npm ci               # install the locked dependencies
npm run dev          # Vite dev server
npm run lint         # ESLint
npm run format:check # Prettier
npm run typecheck    # tsc -b
npm test             # Vitest (jsdom)
npm run build        # tsc -b && vite build
```

CI runs these in the `web` job of `.github/workflows/ci.yml`.

## Run against the local API

```bash
uv run rag-foundry-api   # repo root; API on its configured port
cd apps/web && npm run dev
```

The header shows "API ok vX" when `/health` answers. Set `VITE_API_BASE_URL` (non-secret) if the API is not on the same origin as the dev server.

The API requires a token by default: paste an API token (created with the bootstrap CLI or the admin token API) into the sign-in dialog; it is kept in memory and `sessionStorage` only. Alternatively run the API in explicit dev mode on loopback (`RAG_FOUNDRY_AUTH_MODE=dev`); the UI then shows a dev banner.

## End-to-end tests

Playwright tests in `e2e/*.e2e.ts` cover the main journeys of the pipeline flow and the step pages:

- `/` redirects to `/flow`, which shows the ordered list of the 12 steps.
- A step link or canvas card opens its step page, and selecting a card updates the Inspector.
- The step strip moves between steps and marks exactly the current step.
- Each step page shows one h1, "Step N of 12", the step strip and the Inspector "What it does".
- Switching to Arabic sets `dir="rtl"`.
- At 375 px there is no horizontal scroll, and the Inspector opens as a sheet.

The API is stubbed in the browser (`e2e/stubs.ts`): every `/api/**` and `/health` call gets JSON shaped like `apps/api/openapi.json`, `/api/v1/auth/me` returns a dev-mode user, and requests to any other host are blocked. No API server, database or keys are needed.

Run from `apps/web`:

```bash
npm run e2e                       # starts Vite on 127.0.0.1:5174 and uses your installed Google Chrome
E2E_CHANNEL=msedge npm run e2e    # use installed Microsoft Edge instead
```

No browser is downloaded (do not run `npx playwright install`). These tests are not part of `npm test`, CI or `scripts/tasks.py`.
