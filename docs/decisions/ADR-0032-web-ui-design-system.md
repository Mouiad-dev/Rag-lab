# ADR-0032: Web UI design system (Tailwind CSS v4 + shadcn/ui on Radix)

Date: 2026-12-08
Status: accepted

## Context
The web app (`apps/web`) has hand-written CSS in `Shell.css` only. The P9.6 redesign needs a pipeline-grouped shell, an inspector drawer, light/dark themes, Beginner/Expert mode and many restyled pages, in English and Arabic (RTL). Writing and testing accessible dialogs, sheets, menus and tooltips by hand is costly. The owner approved the new dependencies on 2026-12-08, subject to a licence check (table below).

## Decision
- D1. Tailwind CSS v4, CSS-first: `@import "tailwindcss"` and `@theme inline` in `src/index.css`; no `tailwind.config.*`; `@tailwindcss/vite` plugin.
- D2. shadcn/ui components are copied into `src/components/ui/` and owned by this repo. They sit on Radix through the single `radix-ui` package, not Base UI: one primitive library and Radix `Direction` for RTL.
- D3. `<html dir>` is written only by `src/i18n/index.ts`. A DirectionProvider mirrors it for Radix. Components use logical classes only (`ms-`, `me-`, `ps-`, `pe-`, `start-`, `end-`, `text-start`).
- D4. Light and dark tokens live on `:root` and `.dark` (class on `<html>`, system preference as default, `@custom-variant dark`). Token pairs must meet WCAG AA contrast.
- D5. System fonts only (Latin: `ui-sans-serif, system-ui, "Segoe UI", Roboto, sans-serif`; `:lang(ar)`: `"Segoe UI", "Noto Sans Arabic", "Geeza Pro", Tahoma, sans-serif`). No font CDN. Bundled fonts may be added later under `public/` only after an OFL check.
  Amended 2026-12-15 (P11.2-01): Manrope via `@fontsource-variable/manrope` 5.3.0, OFL-1.1, bundled by Vite; still no font CDN.
- D6. Icons: `lucide-react`. Flow canvas: `@xyflow/react` 13.0.3 in a lazy chunk (task 04, not installed now). Motion: `motion`, honouring `prefers-reduced-motion`. Toasts: `sonner`, themed from the `<html>` `dark` class (no `next-themes`).
- D6a. The flow shows 12 steps built from stages S1-S6, Q1-Q8 and L1 of `config/pipeline_stages.json`. Stages Q0, S7 and QA are not shown in the flow (no screen today).
- D7. Native `select`, `input`, `textarea` and `table` stay native elements, styled with Tailwind.
- D8. Inspector numbers (tokens, latency, cost) come only from API data; otherwise the UI reads "not recorded". No client-side cost arithmetic.
- D9. No runtime third-party network calls from the browser bundle (fonts, icons, analytics).
- D10. Licences and copied-code provenance are recorded below.
- D11. UI preferences (theme, mode, inspector state) are kept in `localStorage`. The API token is never stored there by this decision.

## Alternatives
- Keep hand-written CSS: no dependency cost, but every overlay and menu would need hand-built accessibility and RTL work.
- Base UI primitives: newer, but a second primitive family next to Radix and weaker RTL guidance.
- A full component suite (MUI, Mantine): heavier runtime, theming that fights Tailwind, harder to own and audit.

## Consequences
- Nine runtime packages plus `tw-animate-css` added, pinned exactly; `@types/node` added as a dev dependency. Bundle sizes (`npm run build`): JS 567.41 -> 569.11 kB (gzip 168.33 -> 168.97), CSS 3.38 -> 49.26 kB (gzip 1.12 -> 9.51).
- Tailwind preflight resets element styles; existing `Shell.css` stays until task 02 replaces the shell.
- Rollback: remove the packages, `src/index.css`, `src/components/ui/` and the Vite plugin; pages do not depend on them yet.

## Licence table
Checked with `npm view <pkg>@<ver> license` on 2026-12-08.

| Package | Version | Licence |
|---|---|---|
| tailwindcss | 4.3.5 | MIT |
| @tailwindcss/vite | 4.3.5 | MIT |
| radix-ui | 1.8.4 | MIT |
| lucide-react | 1.89.0 | ISC |
| motion | 15.0.2 | MIT |
| sonner | 2.0.8 | MIT |
| class-variance-authority | 0.7.1 | Apache-2.0 |
| tailwind-merge | 3.7.3 | MIT |
| clsx | 2.1.1 | MIT |
| tw-animate-css | 1.4.0 | MIT |
| @types/node (dev) | 24.19.4 | MIT |

`@xyflow/react` 13.0.3 is not installed here; its licence is checked in task 04. The shadcn CLI (`shadcn` 4.24.1) is run with `npx` only and is not a dependency.

## Copied-code provenance
Files under `apps/web/src/components/ui/` were generated on 2026-12-08 by `npx shadcn@4.24.1 add` (style `radix-nova`) from the shadcn/ui registry (MIT licence): `button`, `badge`, `card`, `alert`, `separator`, `skeleton`, `tooltip`, `sheet`, `tabs`, `dropdown-menu`, `scroll-area`, `collapsible`, `sonner`. Local edits: `sonner.tsx` reads the theme from the `<html>` `dark` class instead of `next-themes`; the `cn` import points to `@/lib/utils`; formatting by Prettier; the CLI wrote the files to a literal `apps/web/@/` folder, so they were moved into `src/components/ui/`; `components.json` was written by hand because `shadcn init` hung; `"use client"` stays in `collapsible`, `dropdown-menu`, `sheet` and `tooltip` (harmless in Vite).

## Evidence
- Tailwind v4 Vite plugin: https://tailwindcss.com/docs/installation/using-vite
- shadcn/ui `components.json` schema (`rtl`, `style`): https://ui.shadcn.com/schema.json
- Package licences: npm registry metadata, table above.
- Uncertainty: contrast ratios are set by token choice and are not yet checked by an automated tool.
