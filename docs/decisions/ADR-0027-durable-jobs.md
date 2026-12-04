# ADR-0027: Durable jobs

Date: 2026-11-29
Status: proposed

## Decision
- A job has a typed definition: type, scoped payload, idempotency key, scheduled time, and retry policy. Its record tracks queued, running, retry_wait, succeeded, failed, or cancelled status, attempt count, timestamps, and engine reference IDs.
- Engines lease a job when claiming it and update its heartbeat while it runs. Recovery requeues abandoned leases; execution is at-least-once, never exactly-once, so handlers must be idempotent.
- Idempotency keys are unique within a scope. A repeat with the same type and payload returns the existing job; a different type or payload is an idempotency conflict.
- Cancellation signals the handler and cancels its task. The engine records cancelled and does not retry it.
- Missed cron occurrences are coalesced into one fire.
- Each attempt uses its own sandbox, which is reaped during recovery. Scope is checked again when a job is claimed or resumed.
- Job retries belong only to the engine. Handlers and graphs never retry a whole job; provider adapters own network retries. A Temporal adapter maps the same RetryPolicy to activity retries and adds no workflow-level retry, avoiding multiplication.

## Consequences
- The same job port and contract checks apply to all engine adapters. Engine-specific features remain in adapters.
- This decision is proposed for owner review; it does not select a durable adapter implementation.

## Evidence
- tests/worker/test_main.py
- tests/worker/jobs/test_memory_engine.py
- tests/worker/jobs/test_postgres_engine_offline.py
- tests/worker/jobs/test_postgres_engine_db.py
- tests/worker/jobs/test_cron.py
- tests/worker/jobs/test_sandbox_lifecycle_db.py
- tests/worker/jobs/test_temporal_mapping.py
- tests/worker/jobs/test_temporal_contract.py

The database tests require `RAGF_TEST_DATABASE_URL`. The Temporal contract test is skipped when no live Temporal server is available.

## Addendum 2026-12: handler timeout

- A handler may declare an optional `timeout_s` (finite number > 0; `None` or absent means no engine-side timeout). It is a handler attribute, not a `JobSpec` or database field, and it is not part of the `JobHandler` protocol, so older handlers still match. `register` rejects invalid values.
- One shared wrapper, `run_handler` in `jobs/registry.py`, applies `asyncio.timeout` and is used by every engine (memory and Postgres now, Temporal in P8.6-06). On expiry it cancels the handler (sandbox cleanup still runs) and raises `JobError("job_timeout")`. A handler's own `TimeoutError` is not a job timeout and maps to `job_handler_error`.
- `job_timeout` is a retryable failure. Retry ownership is unchanged: only the engine's `RetryPolicy` retries it; the handler or wrapper never retries.
- A handler that swallows the cancellation and returns after expiry is recorded as `job_timeout`, not success. A handler that swallows cancellation and never returns, or that blocks without awaiting, cannot be stopped in-process; only Temporal's server-side `start_to_close` timeout is a backstop for that case (P8.6-06).
- `scout.run` gets `timeout_s = 7200` (owner decision 2026-12-04), set in P8.6-06.
- Shared contract check: `check_handler_timeout` (capability `handler_timeout`).
- Temporal (P8.6-06): `timeout_s` travels in the workflow input only for handlers that declare it; the activity `start_to_close` is then `timeout_s + heartbeat_timeout_s + 30` s, otherwise the old 1 day, so running workflows replay unchanged. Activity timeouts map to stable codes: START_TO_CLOSE and SCHEDULE_TO_CLOSE to `job_timeout`, HEARTBEAT to `job_lease_lost`. Existing Temporal schedules keep their stored action args (no `timeout_s`; the schedule id hash does not include it) until the schedule is deleted and recreated.
