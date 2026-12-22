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

There are two Playwright suites. Neither downloads a browser (do not run `npx playwright install`); both use your installed Google Chrome. Neither is part of `npm test`, CI or `scripts/tasks.py`.

### Stubbed suite: `npm run e2e`

Tests in `e2e/*.e2e.ts` run against the Vite dev server. The API is stubbed in the browser (`e2e/stubs.ts`): every `/api/**` and `/health` call gets JSON typed with `components["schemas"]` from `src/api/schema.d.ts` (so API drift fails `npm run typecheck`), `/api/v1/auth/me` returns a signed-in admin, the session refresh returns a fake token, and requests to any other host are blocked and asserted empty. No API server, database or keys are needed.

- `flow.e2e.ts`: old routes redirect (`/documents`, `/chunking`, `/tasks`); `/dev/overview` lists the 12 steps; step links, canvas cards and the step strip; each step page under `/dev/*` has one h1, its title, "Step N of 12" and the Inspector; Arabic sets `dir="rtl"`; at 375 px there is no horizontal scroll.
- `followups.e2e.ts`: Inspector wording on Experiments, safe catalogue error messages, Inspector sheet on narrow screens.
- `pages.e2e.ts`: in English and Arabic, light read-only checks of `/accuracy` (title and "Not recorded"), `/dev/keys` (masked key only), `/files` (two rows) and `/inbox` (approval with Approve and Reject, task with Cancel); one h1 per page; Arabic sets `dir="rtl"`. Nothing is confirmed, so no write is sent.

### Full-stack suite: `npm run e2e:full`

`e2e-full/journey.e2e.ts` runs a real browser against a real local API server with in-memory storage and fake models (`playwright.fullstack.config.ts`). It signs in, asks a question in English and in Arabic, watches the live flow, opens a source, checks cost and signs out. Only localhost traffic is allowed.

Run from `apps/web`:

```bash
npm run e2e                       # starts Vite on 127.0.0.1:5174 and uses your installed Google Chrome
E2E_CHANNEL=msedge npm run e2e    # use installed Microsoft Edge instead
npm run e2e:full                  # the full-stack journey
```
