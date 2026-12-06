# apps/web

React + TypeScript + Vite UI (Arabic RTL and English LTR). Currently a bilingual shell (header, language switch, API status, disabled "planned" navigation) with lint, format check, typecheck and Vitest tests. The UI is not served by Docker yet.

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
