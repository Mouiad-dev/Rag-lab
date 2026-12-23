# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

Versions are tracked in the workspace packages and `apps/web/package.json`; `scripts/release.py check` verifies they agree.

## [1.3.0] - unreleased

Work on branch `v1.3/pipeline-3d`, on top of 1.2.0.

### Added

- Live 3D view of the whole pipeline on the How it works page (`/flow`): 12 steps that you can turn, click and walk through. Ask a question or add a file there and watch the real run go through: each step lights up when it works and shows the number and time the system reported. Nothing moves when nothing runs. The last question can be replayed from its stored events. English and Arabic, light and dark, desktop and phone. No 3D library is used.
- "Make them searchable": admins can index every file that was read, from the 3D view. Before this, a file added in the web app was read but never reached the search index; only the `rag-foundry-index` command could add it.
- `GET /projects/{id}/pipeline-status` with real counts, job states and index build progress, and `POST /projects/{id}/index-versions` to index all read files. Migration 0028 adds `index_versions.planned_chunk_count`.
- A link from Ask to the How it works page.
- Accuracy tests now check the answers too: Faithfulness, Sources correct, Says "I don't know" right, and the time per answer. One slow or bad model reply does not lose the test, and an answer that was cut off or had no source is not counted as "I don't know". The page names the model that checked, counts what is behind each score, and lists the answers to look at. Accuracy contract 1.3.

### Changed

- The license is now MIT for the whole repository, replacing the interim PolyForm Strict License 1.0.0. See `docs/decisions/ADR-0004-open-source-license.md`.

### Fixed

- Accuracy tests work with the real worker: it never loaded the search techniques, so every test failed. A failed test can be started again, the list of questions to look at shows real results, and an error says what is wrong.
- A test set that does not cover all files stops before the run and says so. Scores would not be fair otherwise.
- A question that waits for a slow local model says so after 15 seconds.
- If a local model cannot be reached, the error comes after a few seconds instead of about half a minute. Online models keep the longer wait before a retry.
- A refused upload says why. A new file version is read right away.
- Add user and Edit user show "This project" and a short id instead of a long id.

### Known limits

- Reading a file has no progress inside it: Extract, Normalize and Source anchors run in one job and light up together.
- Questions from Ask do not use the Rerank step yet; the view says so.
- An index holds at most 100 files.

### Not run

- Migration 0028 and the new SQL on Postgres before the first CI run.
- The live view with real Ollama models, on a real phone, or with a screen reader.
- A native-speaker review of the new Arabic text.

## [1.2.0] - unreleased

Work on branch `v1.2/calm-ui-and-login`, not yet merged. The package versions are still 0.1.0. Details and exact results are in `docs/PROGRESS.md` (P11 rows).

### Added

- Sign-in with username and password: short-lived access tokens, rotating refresh sessions, "Stay signed in for 7 days", change password and sign out. An admin manages users on the Users page or with `rag-foundry-auth` (`bootstrap --username`, `create-user`, `reset-password`, `disable-user`). Password sign-in is off until the operator sets `RAG_FOUNDRY_JWT_SECRET`.
- Ask page as the home page: a live flow of five steps (Understand, Search, Pick, Answer, Check), numbered sources, and a drawer that shows the cited text in the file. Run events contract 1.2 carries the step data.
- Cost: the most a question could cost before you ask, the real cost after, a Cost details page and a History page with a daily chart. Unknown costs stay "unknown". `rag-foundry-usage purge` deletes old usage rows; nothing schedules it.
- Controls page for money, privacy, answers, search, speed and files, per user or per project, with admin locks and a monthly spending limit.
- Accuracy page: search results of past tests (hit rate, recall and nDCG at 5, and MRR), a trend, and questions to look at. Admins can start a test after they confirm its estimated cost. Tests use local models only.
- Provider key store: keys encrypted with AES-256-GCM, managed by admins on the Keys tab, with Test connection and `rag-foundry-auth rotate-credentials`. It is off until the operator sets `RAG_FOUNDRY_SECRETS_KEY`.
- Files page (upload, versions, status) and Inbox page (approvals and background tasks).
- Browser tests: `npm run e2e` (stubbed API, including an axe accessibility scan of 12 routes in English, Arabic, the dark theme and at phone size) and `npm run e2e:full` (sign in, ask and check a source against a local in-memory API with fake models).
- CI job `web-e2e` that runs both browser suites.

### Changed

- New Calm design for the web UI, with a top bar: Ask, Files, Cost, History, Accuracy, Controls and For dev.
- The technical pages moved under For dev (`/dev/*`). Old links redirect: `/documents` to `/files`, `/tasks` to `/inbox`, `/settings` to `/dev/models`, and the other lab pages to the same name under `/dev/`.
- The web UI signs in with username and password. API tokens still work, under "Use an API token instead".
- Database migrations 0024 (users and sessions), 0025 (usage), 0026 (controls) and 0027 (provider keys).

### Known limits

- `compose.yaml` does not mount a test-set folder or pass `RAG_FOUNDRY_TEST_SETS_DIR`, so test sets need your own compose override.
- Ask runs local models only. The paid-model and spending controls are stored and checked, but no paid model runs from the Ask page yet.
- Ask does not use these controls yet: search the web, keep full file text in logs, always show sources, allow "I don't know", search by, check best results again, look again, and reuse past answers.
- The Accuracy page shows "Not recorded" for answer quality and speed. No test sets are shipped.
- Only the default embedding model (`bge-m3`) has an answer score floor. With another embedding model, asking fails with `abstention_threshold_unset` until a floor is set.

### Not run

- Live Ollama runs and paid provider runs of the new features. Test connection was tested only with mock transports.
- The new sign-in and pages by hand against the Docker stack.
- A manual screen-reader audit. The axe scan is automated and does not replace one.
- A native-speaker review of the new Arabic text.

## [0.1.0] - unreleased

Pre-release. Open source under the MIT License.

### Added

- Phase status as recorded in `docs/PROGRESS.md`:
  - P1 Foundation, tooling and CI: done.
  - P2 Provider layer (Ollama and one paid provider): in progress; live Anthropic run deferred.
  - P3 Ingestion, source anchors and first vertical slice: in progress; layering step open. Source-anchor geometry and PDF regions are deferred.
  - P4 Chunking curriculum: done; C11 left planned (no layout geometry yet).
  - P5 Retrieval and hybrid search: done.
  - P6 Generation, context, citations and evaluation: in progress; judge-human agreement not measured (0 human labels).
  - P7 Plugin system v1, graph and knowledge techniques: done.
  - P8 Agents, workflows and Tech Scout: done 2026-12-04, with live runs listed below.
  - P9 Web UI: done 2026-12-05; CI web job passed on PR #2.
  - P10 Release hardening: in progress. P10.1 security pass and P10.1b real authentication are recorded; P10.2 one-command install, P10.3 documentation and P10.4 release engineering are planned.
- Technique catalogue: 69 of 72 techniques implemented, 2 blocked (R40, R46), 1 planned (C11). None validated or benchmarked.
- Local-first default: the core path runs with zero paid API keys (Ollama), with a fake provider for offline tests.
- Release version check (`scripts/release.py`): versions must agree, and a tag must match the repo version.

### Changed

- License set to PolyForm Strict License 1.0.0 (interim) on 2026-12-06, then back to MIT on 2026-12-23 (see 1.3.0). See `docs/decisions/ADR-0004-open-source-license.md` for the history.

### Not run

These live or owner-gated runs are recorded as not run in `docs/PROGRESS.md`:

- P2.5 live Anthropic run (paid).
- P4.4 live Ollama run of the model-based chunkers (waiting for owner OK).
- P7.4 paid Anthropic prefix-caching run (R49).
- P9.3 live preview of R19 reranking.
- P9.4 manual check against a running API and Ollama.

Done (live, owner-approved): the deferred Phase 8 live runs on 2026-12-04 (P8.2 SearXNG, P8.3 tools, P8.4 Temporal contract, P8.5 Tech Scout; see `docs/PROGRESS.md` History). CI ran on PR #2 for P9.5/P10.1.

No technique result is claimed as validated or benchmarked in this release.
