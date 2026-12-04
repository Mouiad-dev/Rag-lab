# P8.4 live runs: Temporal server contract and Docker container reap

Status: **run on 2026-12-04** (owner OK "run all" on 2026-12-04). The first Temporal run failed and found three adapter
bugs; after the fix the contract passes on a fresh server. Docker reap passes.

## Temporal contract

Server: Temporal CLI dev server in Docker, pulled with the owner's OK,
`temporalio/temporal:1.10.1@sha256:b228dadf9cdb6c7c02a1394b89dd76f827aac9760e458fce42f0899a10141225`
(Temporal CLI 1.10.1, Server 1.32.2, in-memory persistence), port 7233 on 127.0.0.1 only. SDK `temporalio==1.37.0`
(the `temporal` extra).

```bash
docker run -d --rm --name rf-temporal-dev -p 127.0.0.1:7233:7233 \
  temporalio/temporal:1.10.1@sha256:b228dadf9cdb6c7c02a1394b89dd76f827aac9760e458fce42f0899a10141225 \
  server start-dev --ip 0.0.0.0 --headless
RAG_TEMPORAL_TESTS=1 RAG_TEMPORAL_ADDRESS=127.0.0.1:7233 uv run --extra temporal pytest tests/worker/jobs/test_temporal_contract.py -v -p no:cacheprovider -rs
docker rm -f rf-temporal-dev
```

### Run 1 (code at `d1aff82`): failed

`check_success` failed: "job must run and succeed" (the run stops at the first failed check). After cause 1 was fixed,
running each check on its own showed 3 more failures (`check_cancel_queued`, `check_cancel_running`,
`check_stale_completion_fenced`). Causes:

1. `run_worker` stopped the worker as soon as the handler set the stop event, before the workflow task that closes the
   workflow ran. The handler ran, but the job stayed `running` forever.
2. Handlers that never heartbeat never got cancellation (Temporal delivers it on a heartbeat). A long handler that does
   not heartbeat would also hit the 30 s heartbeat timeout and be retried.
3. `cancel()` returned while the workflow was still running; a job with no activity yet could never be cancelled
   without a worker.

Fix (orchestrator; reviewer round 1 asked for 4 changes, applied in round 2): after stop, `run_worker` keeps polling
until in-flight activities have ended and their workflows have closed (bounded, 10 s; the tracking map keeps only
activities that ended in the last 10 s and is never cleared, so two workers on one engine do not drop each other's
jobs); `_run_activity` heartbeats in the background while the handler runs, and the worker heartbeat throttle is 1 s;
`cancel()` terminates a workflow whose activity has not started (none pending, or only a first attempt still
SCHEDULED) using a fixed reason that reads back as `cancelled`, otherwise (started, or a retry) it requests cancel and
waits up to 10 s for the workflow to close. The record says attempt 0 only when the history has no activity start;
an activity that starts between describe and terminate stops on its next heartbeat and is reported as attempt 1. The shared contract's 0.2 s step deadline
became `STEP_TIMEOUT_S` (still 0.2 s for every engine); only this opt-in Temporal test raises it to 3 s, because each
step is a network round trip. Offline tests added in `tests/worker/jobs/test_temporal_mapping.py`.

### After the fix, a fresh server for each run: pass

3 runs after the first fix and 3 more after the round-2 changes. Each run: 11 checks passed, 8 skipped for capabilities Temporal does not have in this adapter, 0 failed. pytest shows
the test as SKIPPED because it skips when any check is skipped:

- skipped: `check_retry_then_failed` (`fake_clock`); `check_recovery_at_least_once`, `check_fresh_heartbeat_not_recovered`,
  `check_exhausted_lease_fails` (`owns_leases`: Temporal owns leases); the 4 schedule checks (`engine_driven_schedules`:
  Temporal schedules fire on server time).
- passed: success, sandbox lifecycle, non-retryable failure, cancel queued, cancel running, idempotency, idempotency
  conflict, scope isolation, guard denied, payload secret key, stale completion fenced.

A fresh server is needed per run: `check_cancel_running` uses the fixed idempotency key `second-job`, and on a server
that already has that finished workflow the engine correctly returns the existing job instead of running it again.

With the old 0.2 s step limit on the real server, `check_cancel_running`, `check_guard_denied` and
`check_stale_completion_fenced` time out (seen in a debug run); that is round-trip time, not a logic failure.

Not covered: Temporal schedules firing on a real server, worker crash and recovery on a real server, retries with a
real clock, a persistent (non in-memory) Temporal server. Open: auto-heartbeat proves the event loop is alive, not that
the handler makes progress; a hung handler is only stopped by the 1-day start-to-close timeout (same as the Postgres
engine). A per-job-type timeout is not built.

## Docker container reap

New opt-in test `test_reap_run_removes_crash_leftovers` in `tests/live/test_sandbox_container_live.py`: a backend
creates a workspace and a labelled container is left behind (as a crashed worker would leave it); a fresh backend with
no in-memory records reaps both, and a second reap removes nothing.

```bash
RAG_LIVE_SANDBOX=1 RAG_SANDBOX_IMAGE=python@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b \
  uv run pytest tests/live/test_sandbox_container_live.py -m live -v -p no:cacheprovider
# 3 passed, 1 skipped (symlink test, Windows) in 36.12s
```

Docker Desktop engine 29.8.2, image `python:3.12-slim` by digest (already pulled 2026-11-28). The left container was
made with `docker create`, not by killing a real worker process mid-run.

Repeat runs on 2026-12-04 after the round-2 changes: 1 run had `test_isolation_properties` fail (the failure output was
not kept, so the cause is unknown); `test_isolation_properties` alone then passed, and 3 full runs passed
(3 passed, 1 skipped each). Recorded as an unexplained flake: 1 failure in 6 runs of that test today.

## 2026-12-04 re-run (P8.6): handler_timeout, ops tests, sandbox re-run (n=1, not an evaluation)

Each file ran against a FRESH server (`docker run -d --rm --name rf-temporal-dev -p 127.0.0.1:7233:7233
temporalio/temporal:1.10.1@sha256:b228dadf9cdb6c7c02a1394b89dd76f827aac9760e458fce42f0899a10141225 server start-dev
--ip 0.0.0.0 --headless`, 6 s wait, `docker rm -f` after):

```bash
RAG_TEMPORAL_TESTS=1 RAG_TEMPORAL_ADDRESS=127.0.0.1:7233 uv run --extra temporal pytest tests/worker/jobs/test_temporal_contract.py -v -s -p no:cacheprovider -rs
RAG_TEMPORAL_TESTS=1 RAG_TEMPORAL_ADDRESS=127.0.0.1:7233 uv run --extra temporal pytest tests/worker/jobs/test_temporal_live_ops.py -v -s -p no:cacheprovider -rs
```

Schedule list on each fresh server: empty (header only), so there was no scout schedule to delete and the recreate step
did not apply.

Contract: `1 skipped in 8.26s`. The SKIPPED is the capability-skip report, not a failure. Reason, copied:
"Temporal contract checks skipped for missing capabilities: check_retry_then_failed: fake_clock; check_recovery_at_least_once:
owns_leases; check_fresh_heartbeat_not_recovered: owns_leases; check_exhausted_lease_fails: owns_leases;
check_schedule_fires: engine_driven_schedules; check_schedule_restart_coalesces: engine_driven_schedules;
check_disabled_schedule_never_fires: engine_driven_schedules; check_schedule_scope_and_impossible_cron: engine_driven_schedules".
8 checks were skipped for capabilities. `check_handler_timeout` is not in that list, so it ran and did not fail. The test
does not print a per-check pass count, so the number of passed checks is not recorded.

Ops tests: `2 passed in 83.84s`.
- `test_schedule_fires_then_disable_stops`: first_fire_s=1.7, calls_at_disable=1, calls_settled=1, calls_final=1, waited_past_boundary_s=58.7
- `test_killed_worker_job_finishes_on_new_worker_and_reaps`: status=succeeded, record_attempt=2, handler_attempts=[2], recovery_s=15.6, root_empty=True

Docker sandbox re-run (P8.6-10 ACL fix), next to the earlier reap notes (same command as the Docker reap section):
3 runs, each `3 passed, 1 skipped` (32.43 s, 31.74 s, 34.18 s); skip = symlink test ("bind mounts on Docker Desktop for
Windows may not preserve symlinks"). `test_isolation_properties` passed 3 of 3, so the earlier unexplained flake did not
recur in these 3 runs (cause found: Python 3.13 Windows mkdir 0o700 ACL, fixed in P8.6-10).
