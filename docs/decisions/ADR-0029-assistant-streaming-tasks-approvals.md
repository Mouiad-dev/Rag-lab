# ADR-0029: Assistant streaming, tasks and approvals

Date: 2026-12-04
Status: accepted

## Context
P9.4 adds a streamed fast Q&A assistant, a task list for long jobs, and approval requests for write tools. The owner reviewed Q1-Q7 on 2026-12-04, accepted all, and asked for tool flows to be wired too. The public contract is `RunEvent` v1 (`packages/contracts`, JSON Schema `run-event.v1.json`), additive to the run contract; `CONTRACT_VERSION` is unchanged. See `docs/architecture/PROJECT_ARCH.md` section 10 for the proposed endpoints and task states. Affected components: contracts, domain, storage (SQL), API, runner, tools, web.

## Decision
Each decision: owner, accepted 2026-12-04.

- **D1** Streamed fast Q&A runs are bounded asyncio tasks in the API process and share `LocalRunner`'s concurrency slots. This needs exactly one API process: "not live and no terminal event" means interrupted only in that case. The shipped entrypoint (`uvicorn.run(app)`) is single-process. With `WEB_CONCURRENCY > 1` the stream routes refuse with 503 `streamed_runs_single_process`. After a restart, the next read of an unfinished run yields `run_failed{run_interrupted}`. When a subscriber queue overflows, the stream ends without a terminal event and the client reconnects with `Last-Event-ID`.
- **D2** Project-scoped routes: `runs:stream`, `runs/{id}/events`, `runs/{id}/cancel`, `jobs`, `jobs/{id}/cancel`, `approvals`, `approvals/{id}/decision`. The sync `POST .../runs` is unchanged. Request checks (technique, index version state) run before the 202 and return 4xx.
- **D3** SSE uses `fastapi.sse` (present in FastAPI 0.162.0). `id` is the event `seq`, `event` is the type, `data` is JSON. A ping is sent every 15 s. Resume uses `Last-Event-ID` or `?after=`. The web client is fetch-based. No new dependency.
- **D4** Migration 0019 adds `run_events` (all events except `answer_delta`; never the question). `answer_delta` events consume `seq` values but are not persisted, so a replay has seq gaps and no draft text and `approval_requests`. An event over 256 KiB is replaced by `run_failed{event_too_large}`. Retention and purge: open item.
- **D5** Deltas are nonce-filtered draft text, shown as "checking citations". `run_completed` is authoritative. An abstention removes the draft.
- **D6** An approval request binds source, tool, canonical args hash, call actor, scope, expiry (default 15 min) and an optional origin `run_id`. Expiry is computed on read and never written by a failing decide. An approval is reusable until expiry for the identical binding; changed args need a new request. A rejected (denied or expired-and-denied) binding stays rejected: a new request needs changed arguments. Enforced by ADR-0030 D5 (refused unless the project policy allows it; self-decisions flagged).
- **D7** Cancel is idempotent for runs and jobs.
- **D8** Tool flows: `ApprovingToolSource` wraps any `ToolSource` (local, MCP). A write tool without a valid approval creates or reuses a request and fails explicitly with `approval_pending`, `approval_denied` or `approval_expired`, carrying only `approval_id`. R35/R36 runs abstain with that code and list the approval IDs. "Resume" means re-running after the decision, which reuses the approved binding; there is no in-place resume. R35/R36 have no API route yet (open item). R33 calls no `ToolSource` (retrieval tools only), so it needs no change.
- **D9** Requests appear on `/tasks` with their origin run ID. `approval_required` is a non-terminal run event for future streamed tool techniques. No P9.4 streamed technique (R01/R02) calls tools, so nothing emits it yet; this is stated, not hidden.

## Alternatives
- Out-of-process worker queue: more moving parts than a single-user lab needs; D1 keeps the door open.
- WebSocket: no replay semantics; SSE with `Last-Event-ID` gives resume for free.
- Persisting every delta: large and low value; the final response is persisted instead.
- In-place resume of a paused tool run: needs durable run state; deferred, re-run is explicit and testable.

## Consequences
One migration (`0019`); rollback is a downgrade that drops both tables. Multi-process deployment needs a different runner before streamed routes are enabled. Slow subscribers are disconnected rather than buffered without bound. Approval enforcement of requester != approver is in ADR-0030 D5 (P10.1b).

### Open items
- No retention or purge for `run_events` and `approval_requests`.
- Requester != approver: enforced by ADR-0030 D5 (refused unless the project policy allows it; self-decisions flagged).
- Approvals are reusable until expiry for the identical binding.
- A rejected binding stays rejected; a new request needs changed arguments.
- No API path for R35/R36 yet.

## Evidence
Contract tests in `tests/contracts/test_run_events.py` (every type, mismatch rejection, UTC, version, run_id match, Arabic delta, committed schema). No route, table or runner exists yet; those arrive in later P9.4 tasks.
