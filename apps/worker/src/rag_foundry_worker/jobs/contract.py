"""Shared async JobEngine checks; factories use leases of 30 seconds or less.

The recovery checks advance the injected clock by 31 seconds.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict
from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_jobs.ports import JobContext, JobEngine, JobError, ScopeGuard
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_sandbox.ports import SandboxSpec


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


class _Handler:
    payload_model = _Payload
    needs_sandbox: SandboxSpec | None = None

    def __init__(self, run: Callable[[JobContext, _Payload], Awaitable[None]]) -> None:
        self._run = run

    async def run(self, ctx: JobContext, payload: _Payload) -> None:
        await self._run(ctx, payload)


class _AllowGuard:
    async def check(self, scope: Scope) -> None:
        return None


class _DenyGuard:
    async def check(self, scope: Scope) -> None:
        raise JobError("scope_denied", retryable=False)


class _Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value


EngineFactory = Callable[[JobRegistry, ScopeGuard, Callable[[], datetime], Any], Awaitable[JobEngine]]

_SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)


# How long a check waits for one engine step (worker pickup, handler start, terminal status).
# Fits in-process engines; a networked engine's opt-in test may raise it (round trips, not logic).
STEP_TIMEOUT_S = 0.2


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


async def _expect_code(awaitable: Awaitable[Any], code: str) -> None:
    try:
        await awaitable
    except JobError as exc:
        _require(exc.code == code, f"expected {code}, got {exc.code}")
        return
    raise AssertionError(f"expected {code}")


def _spec(
    *,
    payload: dict | None = None,
    key: str | None = None,
    job_type: str = "contract",
    retry: RetryPolicy | None = None,
) -> JobSpec:
    return JobSpec(
        job_type=job_type,
        scope=_SCOPE,
        payload={"value": 1} if payload is None else payload,
        idempotency_key=key or str(uuid.uuid4()),
        run_at=datetime(2026, 1, 1, tzinfo=UTC),
        retry=retry or RetryPolicy(max_attempts=1, backoff_s=0, backoff_factor=1, max_backoff_s=0),
    )


async def check_success(factory: EngineFactory) -> None:
    called = asyncio.Event()
    stop = asyncio.Event()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        _require(payload.value == 1, "handler receives validated payload")
        await ctx.heartbeat()
        called.set()
        stop.set()

    registry = JobRegistry()
    registry.register("contract", _Handler(run))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    created = await engine.enqueue(_spec())
    await engine.run_worker(stop)
    result = await engine.get(created.job_id, _SCOPE)
    _require(called.is_set() and result.status is JobStatus.SUCCEEDED, "job must run and succeed")
    _require(
        result.attempt == 1 and result.heartbeat_at is None,
        "claim increments attempt and completion clears lease",
    )


async def check_sandbox_lifecycle(factory: EngineFactory) -> None:
    stop = asyncio.Event()
    registry = JobRegistry()

    async def succeed(ctx: JobContext, payload: _Payload) -> None:
        _require(ctx.sandbox is not None, "sandbox handle is available to opted-in handlers")
        stop.set()

    handler = _Handler(succeed)
    handler.needs_sandbox = SandboxSpec()
    registry.register("contract", handler)
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    created = await engine.enqueue(_spec())
    await engine.run_worker(stop)
    result = await engine.get(created.job_id, _SCOPE)
    _require(result.status is JobStatus.SUCCEEDED, "sandbox handler succeeds")
    _require(list(engine.sandbox.root.iterdir()) == [], "success removes workspace and owner marker")

    async def fail(ctx: JobContext, payload: _Payload) -> None:
        stop.set()
        raise JobError("job_handler_error")

    handler = _Handler(fail)
    handler.needs_sandbox = SandboxSpec()
    registry = JobRegistry()
    registry.register("contract", handler)
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    stop.clear()
    created = await engine.enqueue(_spec())
    await engine.run_worker(stop)
    result = await engine.get(created.job_id, _SCOPE)
    _require(result.status is JobStatus.FAILED, "sandbox handler error is persisted")
    _require(list(engine.sandbox.root.iterdir()) == [], "handler error removes workspace and owner marker")


async def check_retry_then_failed(factory: EngineFactory) -> None:
    calls = 0
    stop = asyncio.Event()
    clock = _Clock()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        nonlocal calls
        calls += 1
        stop.set()
        raise JobError("job_handler_error")

    registry = JobRegistry()
    registry.register("contract", _Handler(run))
    engine = await factory(registry, _AllowGuard(), clock, None)
    _require_capability(engine, "fake_clock")
    created = await engine.enqueue(
        _spec(retry=RetryPolicy(max_attempts=2, backoff_s=5, backoff_factor=1, max_backoff_s=5))
    )
    await engine.run_worker(stop)
    result = await engine.get(created.job_id, _SCOPE)
    expected_run_at = clock.value + timedelta(seconds=5)
    _require(result.status is JobStatus.RETRY_WAIT, "first retryable failure waits for backoff")
    _require(result.run_at == expected_run_at, "retry run_at uses injected clock plus five seconds")
    clock.value = expected_run_at
    stop.clear()
    await engine.run_worker(stop)
    result = await engine.get(created.job_id, _SCOPE)
    _require(calls == 2 and result.status is JobStatus.FAILED, "retryable failure retries and then fails at limit")
    _require(result.attempt == 2 and result.last_error_code == "job_handler_error", "failure stores code and attempt")


async def check_non_retryable_failure(factory: EngineFactory) -> None:
    calls = 0
    stop = asyncio.Event()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        nonlocal calls
        calls += 1
        stop.set()
        raise JobError("job_handler_error", retryable=False)

    registry = JobRegistry()
    registry.register("contract", _Handler(run))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    created = await engine.enqueue(
        _spec(retry=RetryPolicy(max_attempts=5, backoff_s=0, backoff_factor=1, max_backoff_s=0))
    )
    await engine.run_worker(stop)
    result = await engine.get(created.job_id, _SCOPE)
    _require(calls == 1 and result.status is JobStatus.FAILED, "non-retryable error fails at once")
    _require(result.last_error_code == "job_handler_error", "non-retryable failure stores its registered code")


async def check_cancel_queued(factory: EngineFactory) -> None:
    registry = JobRegistry()
    registry.register("contract", _Handler(_noop))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    created = await engine.enqueue(_spec())
    cancelled = await engine.cancel(created.job_id, _SCOPE)
    _require(cancelled.status is JobStatus.CANCELLED and cancelled.attempt == 0, "queued cancellation is terminal")


async def check_cancel_running(factory: EngineFactory) -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            _require(ctx.cancelled.is_set(), "handler cancellation event must be set before task cancellation")
            stopped.set()
            raise

    registry = JobRegistry()
    second_succeeded = asyncio.Event()

    async def second_run(ctx: JobContext, payload: _Payload) -> None:
        second_succeeded.set()

    async def dispatch(ctx: JobContext, payload: _Payload) -> None:
        if payload.value == 2:
            await second_run(ctx, payload)
        else:
            await run(ctx, payload)

    registry.register("contract", _Handler(dispatch))
    registry.get("contract").needs_sandbox = SandboxSpec()
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    created = await engine.enqueue(_spec())
    stop = asyncio.Event()
    worker = asyncio.create_task(engine.run_worker(stop))
    await asyncio.wait_for(started.wait(), timeout=STEP_TIMEOUT_S)
    result = await engine.cancel(created.job_id, _SCOPE)
    second = await engine.enqueue(_spec(key="second-job", payload={"value": 2}))
    await asyncio.wait_for(second_succeeded.wait(), timeout=STEP_TIMEOUT_S)
    deadline = asyncio.get_running_loop().time() + STEP_TIMEOUT_S
    second_result = await engine.get(second.job_id, _SCOPE)
    while second_result.status is not JobStatus.SUCCEEDED:
        if asyncio.get_running_loop().time() >= deadline:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            raise AssertionError("second job did not reach succeeded")
        await asyncio.sleep(0.005)
        second_result = await engine.get(second.job_id, _SCOPE)
    stop.set()
    await worker
    _require(
        stopped.is_set() and result.status is JobStatus.CANCELLED,
        "running cancellation signals, cancels and does not retry",
    )
    _require(second_result.status is JobStatus.SUCCEEDED, "worker continues after a cancelled job")
    _require(list(engine.sandbox.root.iterdir()) == [], "cancel removes workspace and owner marker")


async def check_payload_secret_key(factory: EngineFactory) -> None:
    registry = JobRegistry()
    registry.register("contract", _Handler(_noop))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    await _expect_code(
        engine.enqueue(_spec(payload={"value": 1, "nested": {"client_token": "x"}})), "payload_secret_key"
    )
    await _expect_code(
        engine.enqueue(_spec(payload={"value": 1, "items": [{"cookie_jar": "x"}]})), "payload_secret_key"
    )


async def check_idempotency(factory: EngineFactory) -> None:
    registry = JobRegistry()
    registry.register("contract", _Handler(_noop))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    first = await engine.enqueue(_spec(key="same-key"))
    again = await engine.enqueue(_spec(key="same-key"))
    _require(first.job_id == again.job_id, "same key, scope, type and payload returns same job")


async def check_idempotency_conflict(factory: EngineFactory) -> None:
    registry = JobRegistry()
    registry.register("contract", _Handler(_noop))
    registry.register("other", _Handler(_noop))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    await engine.enqueue(_spec(key="same-key"))
    await _expect_code(engine.enqueue(_spec(key="same-key", payload={"value": 2})), "idempotency_conflict")
    await _expect_code(engine.enqueue(_spec(key="same-key", job_type="other")), "idempotency_conflict")


async def check_scope_isolation(factory: EngineFactory) -> None:
    registry = JobRegistry()
    registry.register("contract", _Handler(_noop))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    created = await engine.enqueue(_spec())
    other = Scope(tenant_id=str(uuid.uuid4()), project_id=_SCOPE.project_id)
    await _expect_code(engine.get(created.job_id, other), "job_not_found")
    await _expect_code(engine.cancel(created.job_id, other), "job_not_found")


async def check_guard_denied(factory: EngineFactory) -> None:
    stop = asyncio.Event()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        raise AssertionError("scope-denied handler must not be called")

    registry = JobRegistry()
    registry.register("contract", _Handler(run))
    engine = await factory(registry, _DenyGuard(), _Clock(), None)
    created = await engine.enqueue(_spec())
    worker = asyncio.create_task(engine.run_worker(stop))
    deadline = asyncio.get_running_loop().time() + STEP_TIMEOUT_S
    while True:
        result = await engine.get(created.job_id, _SCOPE)
        if result.status is JobStatus.FAILED:
            break
        if asyncio.get_running_loop().time() >= deadline:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            raise AssertionError("guard denial did not reach failed")
        await asyncio.sleep(0.005)
    stop.set()
    await worker
    _require(result.status is JobStatus.FAILED, "scope guard denies before handler call")
    _require(result.last_error_code == "scope_denied", "guard code is recorded without message")


async def check_recovery_at_least_once(factory: EngineFactory) -> None:
    calls = 0
    stop = asyncio.Event()

    class WorkerLost(BaseException):
        pass

    async def run(ctx: JobContext, payload: _Payload) -> None:
        nonlocal calls
        calls += 1
        _require(ctx.sandbox is not None, "lost attempts receive a fresh sandbox")
        if calls == 1:
            raise WorkerLost()
        stop.set()

    registry = JobRegistry()
    handler = _Handler(run)
    handler.needs_sandbox = SandboxSpec()
    registry.register("contract", handler)
    clock = _Clock()
    engine_a = await factory(registry, _AllowGuard(), clock, None)
    _require_capability(engine_a, "owns_leases")
    policy = RetryPolicy(max_attempts=3, backoff_s=0, backoff_factor=1, max_backoff_s=0)
    created = await engine_a.enqueue(_spec(retry=policy))
    try:
        await engine_a.run_worker(asyncio.Event())
    except WorkerLost:
        pass
    else:
        raise AssertionError("simulated worker loss must interrupt the first attempt")
    running = await engine_a.get(created.job_id, _SCOPE)
    _require(running.status is JobStatus.RUNNING and calls == 1, "lost worker leaves a running lease")
    lost_handle = await engine_a.sandbox.create("stored-only-run", running.scope, handler.needs_sandbox)
    await engine_a.store.record_sandbox(
        running.job_id,
        running.scope,
        {"backend_id": lost_handle.backend_id, "sandbox_id": lost_handle.sandbox_id},
    )
    clock.value += timedelta(seconds=31)
    engine_b = await factory(registry, _AllowGuard(), clock, engine_a.store)
    engine_b.sandbox = engine_a.sandbox
    reaped = 0
    original_reap = engine_b.sandbox.reap_run

    async def count_reap(run_id, scope):
        nonlocal reaped
        count = await original_reap(run_id, scope)
        reaped += count
        return count

    engine_b.sandbox.reap_run = count_reap
    _require(await engine_b.recover() == 1, "restart recovers one abandoned running job")
    _require(reaped == 1 and list(engine_b.sandbox.root.iterdir()) == [], "crash recovery reaps workspace and marker")
    await engine_b.run_worker(stop)
    result = await engine_b.get(created.job_id, _SCOPE)
    _require(
        calls == 2 and result.status is JobStatus.SUCCEEDED,
        "recovery executes exactly one more at-least-once attempt",
    )


async def check_fresh_heartbeat_not_recovered(factory: EngineFactory) -> None:
    started = asyncio.Event()
    clock = _Clock()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        started.set()
        await asyncio.Event().wait()

    registry = JobRegistry()
    registry.register("contract", _Handler(run))
    engine = await factory(registry, _AllowGuard(), clock, None)
    _require_capability(engine, "owns_leases")
    created = await engine.enqueue(_spec())
    stop = asyncio.Event()
    worker = asyncio.create_task(engine.run_worker(stop))
    await asyncio.wait_for(started.wait(), timeout=STEP_TIMEOUT_S)
    _require(await engine.recover() == 0, "fresh heartbeat lease is not recovered")
    await engine.cancel(created.job_id, _SCOPE)
    stop.set()
    await worker


async def check_exhausted_lease_fails(factory: EngineFactory) -> None:
    class WorkerLost(BaseException):
        pass

    async def run(ctx: JobContext, payload: _Payload) -> None:
        raise WorkerLost()

    registry = JobRegistry()
    registry.register("contract", _Handler(run))
    clock = _Clock()
    engine_a = await factory(registry, _AllowGuard(), clock, None)
    _require_capability(engine_a, "owns_leases")
    created = await engine_a.enqueue(_spec(retry=RetryPolicy(max_attempts=1)))
    try:
        await engine_a.run_worker(asyncio.Event())
    except WorkerLost:
        pass
    else:
        raise AssertionError("simulated worker loss must interrupt the attempt")
    clock.value += timedelta(seconds=31)
    engine_b = await factory(registry, _AllowGuard(), clock, engine_a.store)
    _require(await engine_b.recover() == 1, "expired lease is handled during recovery")
    result = await engine_b.get(created.job_id, _SCOPE)
    _require(result.status is JobStatus.FAILED, "exhausted lease ends in failed")
    _require(result.last_error_code == "job_lease_lost", "lease exhaustion records job_lease_lost")


async def check_stale_completion_fenced(factory: EngineFactory) -> None:
    started = asyncio.Event()
    finish = asyncio.Event()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await finish.wait()

    registry = JobRegistry()
    registry.register("contract", _Handler(run))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    created = await engine.enqueue(_spec())
    stop = asyncio.Event()
    worker = asyncio.create_task(engine.run_worker(stop))
    await asyncio.wait_for(started.wait(), timeout=STEP_TIMEOUT_S)
    cancel_task = asyncio.create_task(engine.cancel(created.job_id, _SCOPE))
    await asyncio.sleep(0)
    finish.set()
    stop.set()
    result = await cancel_task
    await worker
    _require(result.status is JobStatus.CANCELLED, "late handler success cannot overwrite cancellation")


async def check_schedule_fires(factory: EngineFactory) -> None:
    called = asyncio.Event()
    clock = _Clock()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        _require(payload.value == 1, "scheduled payload is validated")
        called.set()
        stop.set()

    registry = JobRegistry()
    registry.register("contract", _Handler(run))
    engine = await factory(registry, _AllowGuard(), clock, None)
    _require_capability(engine, "engine_driven_schedules")
    _require_capability(engine, "fake_clock")
    await _expect_code(
        engine.add_schedule(_SCOPE, job_type="contract", cron="bad", payload={"value": 1}), "cron_invalid"
    )
    await engine.add_schedule(_SCOPE, job_type="contract", cron="* * * * *", payload={"value": 1})
    await _expect_code(
        engine.add_schedule(_SCOPE, job_type="contract", cron="* * * * *", payload={"value": "bad"}),
        "job_payload_invalid",
    )
    clock.value += timedelta(minutes=1)
    stop = asyncio.Event()
    await engine.run_worker(stop)
    _require(called.is_set(), "due schedule fires and runs its job")


async def check_schedule_restart_coalesces(factory: EngineFactory) -> None:
    calls = 0
    clock = _Clock()
    registry = JobRegistry()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        nonlocal calls
        calls += 1
        stop.set()

    registry.register("contract", _Handler(run))
    first = await factory(registry, _AllowGuard(), clock, None)
    _require_capability(first, "engine_driven_schedules")
    _require_capability(first, "fake_clock")
    await first.add_schedule(_SCOPE, job_type="contract", cron="* * * * *", payload={"value": 1})
    clock.value += timedelta(minutes=3)
    restarted = await factory(registry, _AllowGuard(), clock, first.store)
    stop = asyncio.Event()
    await restarted.run_worker(stop)
    _require(calls == 1, "restart after multiple missed ticks fires the coalesced schedule once")
    _require(await restarted.scheduler.tick(clock()) == 0, "repeated tick does not create a second missed-fire job")


async def check_disabled_schedule_never_fires(factory: EngineFactory) -> None:
    calls = 0
    clock = _Clock()
    registry = JobRegistry()

    async def run(ctx: JobContext, payload: _Payload) -> None:
        nonlocal calls
        calls += 1

    registry.register("contract", _Handler(run))
    engine = await factory(registry, _AllowGuard(), clock, None)
    _require_capability(engine, "engine_driven_schedules")
    _require_capability(engine, "fake_clock")
    schedule = await engine.add_schedule(_SCOPE, job_type="contract", cron="* * * * *", payload={"value": 1})
    await engine.disable_schedule(schedule["schedule_id"], _SCOPE)
    clock.value += timedelta(minutes=2)
    _require(await engine.scheduler.tick() == 0, "disabled schedule is not enqueued")
    stop = asyncio.Event()
    worker = asyncio.create_task(engine.run_worker(stop))
    await asyncio.sleep(0.1)
    stop.set()
    await worker
    _require(calls == 0, "disabled schedule never runs")


async def check_schedule_scope_and_impossible_cron(factory: EngineFactory) -> None:
    clock = _Clock()
    registry = JobRegistry()
    registry.register("contract", _Handler(_noop))
    engine = await factory(registry, _AllowGuard(), clock, None)
    await _expect_code(
        engine.add_schedule(_SCOPE, job_type="contract", cron="0 0 30 2 *", payload={"value": 1}), "cron_invalid"
    )
    schedule = await engine.add_schedule(_SCOPE, job_type="contract", cron="* * * * *", payload={"value": 1})
    other = Scope(tenant_id=str(uuid.uuid4()), project_id=_SCOPE.project_id)
    await _expect_code(engine.disable_schedule(schedule["schedule_id"], other), "schedule_not_found")
    _require_capability(engine, "engine_driven_schedules")
    _require_capability(engine, "fake_clock")
    clock.value += timedelta(minutes=1)
    _require(await engine.scheduler.tick() == 1, "a foreign-scope disable leaves the schedule active")


async def check_schedule_upsert_per_scope_and_type(factory: EngineFactory) -> None:
    registry = JobRegistry()
    registry.register("contract", _Handler(_noop))
    engine = await factory(registry, _AllowGuard(), _Clock(), None)
    _require_capability(engine, "engine_driven_schedules")
    first = await engine.add_schedule(_SCOPE, job_type="contract", cron="* * * * *", payload={"value": 1})
    await engine.disable_schedule(first["schedule_id"], _SCOPE)
    second = await engine.add_schedule(_SCOPE, job_type="contract", cron="0 * * * *", payload={"value": 1})
    _require(second["schedule_id"] == first["schedule_id"], "same scope and type gives one schedule")
    _require(second["cron"] == "0 * * * *", "the new cron is applied")
    _require(second["next_fire_at"] != first["next_fire_at"], "next_fire_at comes from the second call")
    _require(second["enabled"] is False, "upsert keeps enabled unchanged")


async def check_handler_timeout(factory: EngineFactory) -> None:
    async def run_case(run: Callable[[JobContext, _Payload], Awaitable[None]]):
        stop = asyncio.Event()

        async def wrapped(ctx: JobContext, payload: _Payload) -> None:
            stop.set()
            await run(ctx, payload)

        handler = _Handler(wrapped)
        handler.timeout_s = 0.05
        registry = JobRegistry()
        registry.register("contract", handler)
        engine = await factory(registry, _AllowGuard(), _Clock(), None)
        _require_capability(engine, "handler_timeout")
        created = await engine.enqueue(_spec())
        await asyncio.wait_for(engine.run_worker(stop), timeout=STEP_TIMEOUT_S)
        return await engine.get(created.job_id, _SCOPE)

    async def hang(ctx: JobContext, payload: _Payload) -> None:
        await asyncio.Event().wait()

    result = await run_case(hang)
    _require(
        result.status is JobStatus.FAILED and result.last_error_code == "job_timeout" and result.attempt == 1,
        "a handler exceeding timeout_s fails with job_timeout",
    )

    async def swallow(ctx: JobContext, payload: _Payload) -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return None

    result = await run_case(swallow)
    _require(
        result.status is JobStatus.FAILED and result.last_error_code == "job_timeout",
        "a handler that swallows the timeout cancellation is still job_timeout",
    )

    async def own_timeout(ctx: JobContext, payload: _Payload) -> None:
        raise TimeoutError

    result = await run_case(own_timeout)
    _require(
        result.status is JobStatus.FAILED and result.last_error_code == "job_handler_error",
        "a handler's own TimeoutError is job_handler_error, not job_timeout",
    )


async def _noop(ctx: JobContext, payload: _Payload) -> None:
    return None


class CapabilityMissing(Exception):
    """A shared contract check needs an engine capability it does not provide."""

    def __init__(self, capability: str) -> None:
        super().__init__(f"engine lacks required capability: {capability}")
        self.capability = capability


def _require_capability(engine: JobEngine, capability: str) -> None:
    capabilities = engine.capabilities
    if capability not in capabilities:
        raise CapabilityMissing(capability)


JOB_ENGINE_CHECKS = (
    check_success,
    check_sandbox_lifecycle,
    check_retry_then_failed,
    check_non_retryable_failure,
    check_cancel_queued,
    check_cancel_running,
    check_idempotency,
    check_idempotency_conflict,
    check_scope_isolation,
    check_guard_denied,
    check_recovery_at_least_once,
    check_payload_secret_key,
    check_fresh_heartbeat_not_recovered,
    check_exhausted_lease_fails,
    check_stale_completion_fenced,
    check_schedule_fires,
    check_schedule_restart_coalesces,
    check_disabled_schedule_never_fires,
    check_schedule_scope_and_impossible_cron,
    check_schedule_upsert_per_scope_and_type,
    check_handler_timeout,
)
