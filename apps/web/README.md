# apps/web

React + TypeScript + Vite UI (Arabic RTL and English LTR). Currently a placeholder page with lint, format check, typecheck and one Vitest test. The UI is not served by Docker yet.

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
