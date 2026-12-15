# Rag-lab v1.2: Calm UI, live pipeline, cost, accuracy, controls and real login

Paste everything below into Claude Code, opened at the root of the `Mouiad-dev/Rag-lab` repo, with the
`design/` folder from this zip copied to `docs/design/v1.2/` in the repo (or tell Claude Code where it is).

---

## Your job

Build **Rag-lab v1.2** in this repo. It is a full revamp of the web UI plus a real username/password
login, done before v2. The look is fixed by the design files in `docs/design/v1.2/` (style name: **Calm**,
deep green, soft grey background, rounded white cards, a little dashboard feel). Users must not need to
know any RAG tech to use the app. Tech details live only behind the **For dev** button.

Work on a **new branch** `v1.2/calm-ui-and-login` from the latest `main`, and finish with **one pull
request** to `main`. Do not merge it and never push to `main`.

## Read first

1. `CLAUDE.md` (non-negotiables and commands). Follow them. Note: its "no application code yet" line
   is out of date; the code exists.
2. `docs/PROGRESS.md` (top section only), `docs/architecture/SUMMARY.md`, `docs/HANDOFF.md`.
3. `docs/design/v1.2/README.md` and every `.dc.html` file in `docs/design/v1.2/`.
4. The existing code you will touch:
   - Web: `apps/web/src/router.tsx`, `components/` (Shell, TopBar, AppSidebar, SignInDialog, useMe),
     `assistant/`, `flow/`, `documents/`, `inspector/`, `tasks/`, `settings/`, `pipelines/`,
     `retrieval/`, `chunking/`, `catalogue/`, `scout/`, `experiments/`, `i18n/`.
   - API: `apps/api/src/rag_foundry_api/` (`auth.py`, `tokens.py`, `oidc.py`, `auth_cli.py`,
     `auth_rate_limit.py`, `admin_tokens.py`, `me.py`, `run_hub.py`, `run_stream.py`, `settings_view.py`,
     `experiments.py`, `limits.py`).
   - Cost: `packages/providers/src/rag_foundry_providers/budget.py` (`worst_case_chat_cost`,
     `worst_case_embed_cost`, `RunBudget`) and `usage.py` (`estimate_cost`).
   - Quality: `packages/evaluation/` (`metrics.py`, `judge.py`, `judge_eval.py`, `cost_latency.py`),
     `packages/answering/` (`claims.py` `validate_citations`).
   - Events: `packages/contracts` `run_events`, `packages/answering` `events.py` (StageEvent,
     EvidenceEvent, DeltaEvent).
   - Storage: `packages/storage/src/rag_foundry_storage/sql/` (repositories, `uow.py`, Alembic
     `migrations/versions/`).
   - Config: `config/experiment.example.json`, `config/providers.example.json`.

## How to work

- Use the repo's own workflow (`docs/plan/AGENT_WORKFLOW.md`): `planner` first turns this prompt into a
  new roadmap step **P11 v1.2** with small task specs in `docs/tasks/` (template
  `docs/templates/TASK.md`), then `coder` implements one spec at a time, then `reviewer` checks each.
- Keep commits small, one spec per commit, with clear messages.
- Verify every new library against its current official docs and lock exact versions (uv lock and
  package-lock).
- Never break: the local Ollama path with zero paid keys, provider ports, tenant scope, source anchors,
  the 72 catalogue entries, English and Arabic (RTL) UI.
- No secrets in code, configs, logs, traces, test fixtures or the PR. No paid model calls and no large
  downloads while building or testing.
- Never inflate status or test counts. Write exact commands and results in `docs/PROGRESS.md`.

## The design files

`docs/design/v1.2/*.dc.html` are HTML mockups from a design tool. Read them as the visual spec:

- `{{name}}` is a value from the page's `renderVals()` in the `<script type="text/x-dc">` at the end.
- `<sc-for list=... as=...>` repeats a block; `<sc-if value=...>` shows a block when true.
- `class Component extends DCLogic` holds mock state and behaviour (for example the timer that fakes
  the live flow). Use it to understand behaviour only. In the real app, data comes from the API.
- All numbers in the mockups are made up. Never copy them into code.

Rebuild the screens in the existing React + TypeScript + TanStack Router + Tailwind stack, with
reusable components. Match layout, spacing, colours, type and wording. Design tokens:

| Token | Value |
|---|---|
| Page background | `#F3F6F4` |
| Card | `#FFFFFF`, radius 16px, no heavy shadow |
| Text | `#0B1F17`; secondary `#24392F`; muted `#3F5A4E` |
| Primary (buttons, active nav pill) | `#065F46`, hover `#064E3B`, text white |
| Chart series | `#047857` (single series, no legend, hover tooltip) |
| Lines and soft fills | `#DCE5E0`, `#EEF2EF`, `#C9D6CF` |
| Warning / partly true | bg `#FEF3C7`, text `#78350F` |
| Error / not true | bg `#FEE2E2`, text `#7F1D1D` |
| Font | Manrope 400-800 (self-host it; no Google Fonts call at runtime) |
| Pills and toggles | fully rounded (999px) |

Support dark mode with its own chosen colours (keep contrast at WCAG AA or better) and RTL for Arabic.
Keep every text string in `i18n` (en and ar). Keep words short and plain: A1-level English.

## Pages (only what is really needed)

Top bar: `Rag-lab` · nav pills **Ask, Files, Cost, History, Accuracy, Controls** · a dark **For dev**
button · user menu (name, Sign out). Admins also see **Users** and **Inbox** in the user menu (or as
pills if space allows).

| Route | Page | Design file | Built from today's |
|---|---|---|---|
| `/login` | Sign in | `01-sign-in` | `SignInDialog` (replace) |
| `/` | Ask | `02-ask-live-flow-top` | `/assistant` |
| `/files` | Files | (no mockup; use the Calm cards and table style) | `/documents` + version pages |
| `/flow` | How your files are used | `03-rag-flow` | `/flow` |
| `/cost` | Cost details | `04-cost` | new |
| `/history` | Cost history | `05-cost-history` | new |
| `/accuracy` | Accuracy | `06-accuracy` | parts of `/experiments` |
| `/controls` | Your controls | `07-controls` | parts of `/settings` |
| `/dev` | For dev | `08-for-dev-keys` | `/settings`, `/pipelines`, `/retrieval`, `/chunking`, `/catalogue`, `/scout`, `/experiments` |
| `/inbox` | Inbox (approvals and tasks) | (no mockup) | `/tasks` |
| `/users` | Users (admin) | (no mockup) | new |

`00-page-map` shows the page list. Do not delete any feature: the old lab pages move into tabs inside
**For dev** (Keys and providers, Techniques, Pipelines, Retrieval test, Chunking test, Catalogue, Scout,
Experiments). Old routes redirect to the new ones.

## Feature specs

### 1. Ask page with live pipeline (top strip)

- One big question box, the answer, and source chips `[1] [2]`.
- **Live flow strip at the top** (the owner may later switch to the bottom bar `02b` or the side panel
  `02c`; build the flow as one component with a `placement` prop: `top | bottom | side`, default `top`).
- Stops: **Understand → Search → Pick → Answer → Check**. Each stop shows waiting, running (animated),
  done, or failed, and is clickable. The detail line shows: what it did in plain words, technique and
  model (plain name), tokens, time, and cost for that step.
- Drive it only from **real run events** over the existing SSE stream (`run_stream.py`, Last-Event-ID
  replay). Today `StageEvent` carries only `name`. Extend the run-events contract (bump its version,
  keep old events readable) so each stage sends `started` and `finished` with `elapsed_ms`, item counts
  (for example 20 pieces found, 5 picked), tokens in/out, model profile id, and `cost_usd` (decimal
  string or `null` when unknown). Map internal stage names to the 5 user stops in one table in code.
- Cost cards next to the answer: **Before: up to $X** (shown before the run starts) and **After: $Y**
  (counting… until the run ends). Local models show **Free**. Unknown price shows **unknown**, never a
  guess.

### 2. Source drawer

- Clicking `[n]` (or a source in the list) opens a drawer (bottom sheet on Ask; side panel on wide
  screens is fine) with: file name, page, the full passage, and the **cited text highlighted**.
- Use the existing source anchors and inspector code for offsets. Keep provenance end to end; the
  highlight must come from anchor offsets, not text search.
- "Open file" goes to the file view at that spot. Keyboard: Esc closes, focus returns to the chip.
- Retrieved text is untrusted: render as text, never as HTML.

### 3. Cost before and after (Cost page)

- New endpoint to estimate a question before running it, for example
  `POST /projects/{project_id}/runs:estimate` with the same body as a run. It uses
  `worst_case_chat_cost` and `worst_case_embed_cost` with the effective pipeline (context
  `max_input_tokens`, `reserve_output_tokens`, retrieval rounds, reranker) and returns a per-step upper
  bound and a total. Local profiles return 0.
- After the run, per-step real cost from `estimate_cost` (`Usage.estimated_cost_usd`). `None` → unknown.
- Cost page (`04-cost`): 4 cards (Before, Real with % less, Tokens in/out, Paid steps), a per-step table
  (Step, Model or technique, Tokens in, Tokens out, Before, After) with a total row, a "How we count"
  box, and the cost of preparing files (embedding).
- Use `Decimal` end to end on the server; format in the UI only.

### 4. Cost history

- Persist usage per run and per step: new table (for example `run_usage`: tenant, project, run id,
  actor, step, provider, model profile, tokens in/out, cached tokens, cost_usd nullable, estimated_max,
  created_at) via a new Alembic migration and a repository behind the UoW.
- Endpoints: daily buckets for 7 or 30 days, month total, today total, average per question, estimate
  vs real ratio, recent questions list (paged). Scoped by tenant and project; admins can see all users,
  others only their own.
- Page (`05-cost-history`): 7/30 day toggle, cards (This month of cap with progress bar, Today, Per
  question, Estimate vs real), a bar chart "Real cost per day" (single series, hover tooltip with date,
  cost, count; an accessible table view), and a Recent questions table.
- Monthly cap comes from the Controls settings (feature 6). When the cap is reached, paid steps stop
  and the UI says so in plain words.
- Add retention: purge usage rows older than a setting (default 400 days).

### 5. Accuracy page

- Show the metrics the repo already has, with plain names and the tech name small under each:
  - Faithfulness = answers backed by the sources (judge rubric `answer-support`: supported /
    partially_supported / unsupported; also `claim_support`).
  - Sources correct = `citation_accuracy` (and `validate_citations` counts).
  - Says "I don't know" right = `abstention_correctness`.
  - Search: hit rate@5, recall@5, nDCG@5, MRR.
  - Speed: time to first token and end-to-end (`ttft_ms`, `end_to_end_ms`).
- A faithfulness trend over the last test runs (single series line, hover), a table of answers to look
  at (question, judge label badge, short reason), and the note: "A second model checks this. It can be
  wrong." Judge output is never shown as truth.
- **Run a test** button: pick a test set, show the cost estimate first, ask to confirm, then start the
  existing experiment run. Paid judges run only when paid calls are on and under the cap.
- Data comes from the existing experiment records; add read endpoints if missing. Never fake numbers;
  show an empty state when no test has run.

### 6. Controls (17 switches)

Plain labels, each with a one-line effect (cost, accuracy, speed, privacy). Map each to the existing
config (`config/experiment.example.json`) and store per project, with optional per-user overrides and
an **admin lock** per control. Validate on the server with strict ranges.

| Group | Control | Config it maps to |
|---|---|---|
| Money | Use paid online models | `budget.paid_calls_enabled` |
| Money | Max cost per question | `budget.max_api_cost_usd` (per run) |
| Money | Max cost per month | new monthly cap (feature 4) |
| Privacy | Send file text to online models | `privacy.send_document_text_to_remote_provider` |
| Privacy | Search the web if files have no answer | `privacy.web_fallback` |
| Privacy | Keep full file text in logs | `privacy.trace_raw_source_text` |
| Answers | Always show sources | `generation.require_citations` |
| Answers | Allow "I don't know" | `generation.allow_abstention` |
| Answers | How creative (Exact / A little / More) | `generation.temperature` (0 / 0.3 / 0.7) |
| Answers | How many sources to read (3 / 5 / 8) | `retrieval.final_k` |
| Search | Search by Meaning / Words / Both | dense / BM25 / hybrid with RRF fusion |
| Search | Check best results again | `retrieval.reranker` |
| Search | Look again if not found (0 / 1 / 2) | `workflow.max_retrieval_rounds` |
| Speed | Max wait per question | `budget.max_case_seconds` |
| Speed | Reuse past answers | cache mode |
| Files | Piece size (200 / 400 / 800) | `chunking.target_size` |
| Files | Overlap (0 / 60 / 120) | `chunking.overlap` |

Privacy switches default to **off**. Paid models default to **off**. The page shows "Next question: up
to $X" from the estimate endpoint, updated as switches change, and whether data stays on this computer.
A chunking change needs re-indexing: say so and start it only after the user confirms.

### 7. For dev: keys and providers (n8n style)

- Layout like n8n credentials: a list of saved credentials (icon, name, provider, created, last used,
  status), a **+ Add credential** button, a modal: step 1 pick an app (Ollama, Anthropic, LM Studio,
  vLLM, Moonshot, any OpenAI-compatible), step 2 a form with fields for that provider (Name, API key,
  Base URL, default models), a **Test connection** button with a green "Connection tested successfully"
  or a clear error, then Save. Edit, rename, delete (with confirm).
- **Locked key store**: new table for credentials, the secret encrypted at rest with an authenticated
  cipher (AES-GCM or Fernet from `cryptography`) under a master key read from an env var (for example
  `RAG_FOUNDRY_SECRETS_KEY`); support key rotation (key id per row). The API never returns a secret,
  only the last 4 characters. Secrets never reach logs, traces, events, errors or the OpenAPI examples.
  Only admins can create or change credentials; every change is audited (who, when, what, never the
  secret).
- The providers registry reads keys from the store first, then env vars as today. Model calls still go
  only through `packages/providers` ports.
- Test connection must not spend money: use a free call (model list or a health endpoint). If a
  provider has no free check, say "Saved, not tested".
- Other tabs show the techniques used per stage (catalogue ids, model profiles), and the existing lab
  pages.

### 8. Real login (username and password, JWT)

- New `users` table: id, tenant, username (unique, case-insensitive), display name, password hash,
  roles (admin, member), projects, disabled, created_at, password_changed_at, last_login_at.
- Hash with **Argon2id** (`argon2-cffi`, current recommended parameters; rehash when parameters
  change). Password rules: at least 12 characters, block very common passwords.
- `POST /auth/login` → returns a short-lived **access token** (JWT, 15 minutes; claims `sub`, `tid`,
  `roles`, `projects`, `jti`, `iat`, `exp`, `iss`, `aud`; sign with `pyjwt` already in the repo, with an
  asymmetric key or a strong HS256 secret from env) in the response body, and sets a **refresh token**
  in an `HttpOnly; Secure; SameSite=Strict` cookie scoped to `/auth`.
- Refresh tokens are opaque random values stored only as hashes, 7 days with "Stay signed in", else
  until the browser closes. **Rotate on every refresh** and detect reuse: if an old refresh token is
  used again, revoke the whole family.
- `POST /auth/refresh`, `POST /auth/logout` (revoke the family, clear the cookie), `GET /me` (existing).
  Add a CSRF check for cookie routes (custom header plus SameSite).
- The web keeps the access token **in memory only** (never localStorage), refreshes silently before it
  expires, and goes to `/login` on 401.
- Same error and similar timing for unknown user and wrong password. Reuse `FailedAuthLimiter` for
  per-IP and per-username limits with a short lockout. Log sign-in success and failure without the
  password or token.
- Add a `JwtSessionAuthenticator` to the existing authenticator chain. Keep `ragf_` API tokens (for
  scripts and the CLI) and OIDC working. Dev mode stays for local dev only.
- CLI: extend `rag-foundry-auth` with `create-user`, `reset-password`, `disable-user` (password read
  from a prompt, never from argv). `bootstrap` creates the first admin.
- **Users page** (admin): list, add user, reset password (shows a one-time temporary password, user
  must change it at next sign-in), disable, change role and projects. Users can change their own
  password from the user menu.
- Sign-in page per `01-sign-in`: username, password with Show/Hide, "Stay signed in for 7 days", Sign in,
  "Forgot? Ask your admin". Arabic and RTL too.
- Write an ADR for login and one for the key store in `docs/decisions/`.

## Tests (must pass before the PR)

- API (pytest): password hashing and rehash; login ok, wrong password, unknown user, disabled user,
  lockout; access token expiry and bad signature; refresh rotation and reuse detection; logout revokes;
  CSRF check; ragf_ tokens and OIDC still work; tenant and project scope on every new endpoint; key store
  encrypt/decrypt round trip, wrong key fails, secret never in responses or logs (assert on captured
  logs); estimate endpoint (local = 0, unknown price = null, paid profile upper bound); usage history
  buckets and scope; controls validation and admin lock; new run-event fields and replay.
- DB tests (`-m db`) for every new repository and migration (up and down).
- Web (vitest + Testing Library): every page renders in en and ar; live flow component moves through
  states from mocked events; source drawer opens, highlights, Esc closes and returns focus; cost cards
  show Free / unknown / values; controls update the estimate; login form and silent refresh; old routes
  redirect.
- E2E (playwright): sign in → ask (fake provider) → watch the live flow → open a source → see cost →
  sign out.
- Accessibility: keyboard paths, focus rings, labels, contrast AA in light and dark.
- Run and record exact results: `uv run python scripts/tasks.py check`, `uv run pytest -m db` (compose
  testdb as in `docs/HANDOFF.md`), and in `apps/web`: `npm run typecheck`, `npm run lint`,
  `npm run format:check`, `npm test`, `npm run e2e`, `npm run check:api`. Regenerate
  `apps/api/openapi.json` (`uv run python scripts/export_openapi.py`) and `npm run gen:api`.

## Finish

1. Update `docs/PROGRESS.md` (step P11 v1.2, exact commands and results, open items), `CHANGELOG.md`
   (v1.2.0 unreleased), and the README quickstart (bootstrap the first admin, set the secrets key and JWT
   secret).
2. Push the branch and open **one PR** to `main` titled "v1.2: Calm UI, live pipeline, cost, accuracy,
   controls and username/password login". In the description: Before / After in plain words, the list of
   pages, screenshots of each page (light, dark, Arabic), what changed in the API and DB (migrations),
   new env vars, test results, and open items. Do not merge.
3. Report back to me in simple words: what was built, what was not, and anything I must do (for example
   set new env vars, run the bootstrap, review Arabic text).

## Do not

- Do not merge, push to `main`, tag or release.
- Do not make paid model calls, store real keys, or commit any secret.
- Do not remove catalogue entries or lab features; move them under For dev.
- Do not show tech words on user pages except in small grey hints and in For dev.
- Do not copy numbers from the mockups into code or tests as real data.
