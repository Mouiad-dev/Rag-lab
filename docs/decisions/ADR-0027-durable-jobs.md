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
