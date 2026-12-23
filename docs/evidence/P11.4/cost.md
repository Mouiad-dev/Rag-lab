# P11.4 evidence: cost

Status: built 2026-12-16 on branch `v1.2/calm-ui-and-login` (not pushed, no PR yet). Every spec P11.4-03..12 had one reviewer round (subagent); fixes from the reviews are listed per spec. Decision record: [ADR-0036](../../decisions/ADR-0036-cost-estimate-and-usage-ledger.md).

## What each spec delivered

- P11.4-00..02 (committed earlier): ADR-0036, run estimate core (upper bound per step), domain run-usage port with contract checks and `NoMonthlyCap`.
- P11.4-03 (c412612): SQL run-usage repository, `SqlIndexRepository.max_chunk_chars`, migration `0025_run_usage` (`run_usage_runs`, `run_usage`; money as `numeric` without scale; every query scoped by tenant and project except the all-tenant purge). Review fix: domain `provider` length 128 -> 64 to match the column.
- P11.4-04 (0703e89): stage usage summaries (kept even with no event sink), unclaimed records go to an `other` row, `build_run_usage` (unknown cost stays unknown; 160-code-point question preview).
- P11.4-05 (9fd0424): `LocalRunner.estimate` (no model call); monthly cap and `cost_unbounded` checks before any model call (both 409); usage rows saved when a run completes, fails or is cancelled; a failed save never breaks the answer (warning `usage_not_recorded`).
- P11.4-06 (ee0a63c): `POST /api/v1/projects/{project_id}/runs:estimate` (scope first, money as decimal strings, no model call, no usage write). Review fixes: route added to the tenant security matrix; a configured cap is also shown for local runs.
- P11.4-07 (4ac6a9c): usage history API (`/usage/summary`, `/usage/runs`, `/usage/runs/{run_id}`); members see only their own runs. Review fix: `saved_percent` is no longer clamped at 0; a real cost above the estimate shows as a negative percent.
- P11.4-08 (f64249a): `rag-foundry-usage purge [--days N]` (default 400 days, allowed 30..3650, all tenants). Review fix: any database error prints a fixed code only (`purge failed: store_error`), never driver text.
- P11.4-09 (ef7da23): web cost API client, Before card on the Ask page from `runs:estimate`, cap and unbounded messages, today/month line. Review follow-up: `month.unknown_cost` added to the API so the month total shows "unknown" when any cost this month is unknown.
- P11.4-10 (17e5cf3): Cost details page at `/cost`.
- P11.4-11 (7c84cba): daily cost chart (plain SVG, no new dependency).
- P11.4-12 (a09ee85): History page at `/history`; the chart tip says "Known cost" on days with an unknown cost.

## Commands and results (orchestrator, 2026-12-16, after P11.4-12)

- `uv run python scripts/tasks.py check`: exit 0, 5215 passed, 218 skipped.
  - A first run the same day gave 5127 passed, 283 skipped: a coder had run plain `uv sync --locked`, which removed the optional extras (`mcp`, `torch`, `PIL`). After `uv sync --locked --all-packages --all-extras` the rerun above gave the normal skip count.
- `python scripts/verify_package.py`: exit 0 (PASS).
- Compose testdb, `uv run pytest -m db -q`: 214 passed, 3 skipped, 0 failed. The earlier open failure `test_read_only_uow_rejects_every_repository_write` passes since migration 0025.
- In `apps/web` after P11.4-12: `npm.cmd test` 40 files, 550 passed; `npm.cmd run typecheck`, `lint`, `format:check`, `check:api`, `build` exit 0. Repo root `uv run pytest tests/repo/test_web_ascii.py -q`: 2 passed.
- Purge against Postgres (P11.4-08): seeded one run dated 2020-01-01 and one dated now; `uv run rag-foundry-usage purge` printed `deleted 1 usage runs older than 2025-11-11 UTC`, a second run printed `deleted 0 ...`.
- Per-spec commands and results are in each spec's Result section (`docs/tasks/P11.4-03..12`).

## Limits

- The cap check exists but cannot trigger for API runs yet: `LocalRunner` still refuses paid models, and no cap is stored until P11.5 (`NoMonthlyCap`).
- The estimate is an upper bound (bytes counted as tokens, times the number of tries), not a forecast.
- Index (file preparation) cost is not recorded.
- Days are UTC. Question previews (first 160 code points) are stored and are deleted by the purge after the retention days.
- Purge is a manual CLI; nothing schedules it.
- Two runs at the same time can both pass the cap check (to handle with P11.5 budget sizing).
- On streamed runs the `usage_not_recorded` warning reaches only the returned response, not the stream.
- When a new question is blocked by the cap, the previous answer stays on screen under the cap message.
- No paid call was made. All cost values in tests are made up; none come from the mockups.
- No manual browser check was done. Arabic strings need a native-speaker review.
