"""Offline error mapping and redaction checks for the PostgreSQL engine."""

import asyncio
import functools
import sys
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel, ConfigDict
from rag_foundry_domain.documents import Scope
from rag_foundry_worker.jobs.models import JobRecord, JobSpec, JobStatus, RetryPolicy
from rag_foundry_worker.jobs.ports import JobContext, JobError
from rag_foundry_worker.jobs.postgres import PostgresJobEngine, _Context
from rag_foundry_worker.jobs.registry import JobRegistry

_SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)
_NOW = datetime(2026, 1, 1, tzinfo=UTC)


def run(coro_fn):
    @functools.wraps(coro_fn)
    def wrapper(*args, **kwargs):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            return runner.run(coro_fn(*args, **kwargs))

    return wrapper


class FakeStore:
    def __init__(self):
        self.record = None
        self.spec = None

    async def insert_or_get(self, spec, now=None):
        self.spec = spec
        self.record = JobRecord(
            job_id="job-1",
            run_id="run-1",
            status=JobStatus.QUEUED,
            attempt=0,
            scope=spec.scope,
            created_at=_NOW,
            updated_at=_NOW,
            run_at=spec.run_at,
        )
        return self.record

    async def get(self, job_id, scope):
        return self.record if self.record and self.record.job_id == job_id and self.record.scope == scope else None

    async def get_spec(self, job_id):
        return self.spec if self.record and self.record.job_id == job_id else None

    async def claim(self, worker_id, now, lease_s, limit):
        if self.record.status not in (JobStatus.QUEUED, JobStatus.RETRY_WAIT) or self.record.run_at > now:
            return []
        self.record = self.record.model_copy(
            update={
                "status": JobStatus.RUNNING,
                "attempt": self.record.attempt + 1,
                "run_id": "run-2",
                "updated_at": now,
                "heartbeat_at": now + timedelta(seconds=lease_s),
            }
        )
        return [self.record]

    async def heartbeat(self, job_id, scope, worker_id, now, lease_s):
        return False

    async def finish(self, job_id, scope, worker_id, attempt, now, *, status, code=None):
        self.record = self.record.model_copy(
            update={"status": status, "last_error_code": code, "updated_at": now, "heartbeat_at": None}
        )
        return True

    async def schedule_retry(self, job_id, scope, worker_id, attempt, at, now, *, code=None):
        self.record = self.record.model_copy(
            update={"status": JobStatus.RETRY_WAIT, "run_at": at, "last_error_code": code, "updated_at": now}
        )
        return True

    async def request_cancel(self, job_id, scope, now):
        self.record = self.record.model_copy(update={"status": JobStatus.CANCELLED, "updated_at": now})
        return self.record

    async def take_expired(self, now, limit):
        return []


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


class Handler:
    payload_model = Payload

    async def run(self, ctx: JobContext, payload: Payload):
        raise RuntimeError("private-password-value")


class AllowGuard:
    async def check(self, scope):
        return None


@run
async def test_error_code_mapping_and_log_redaction(caplog):
    caplog.set_level("INFO", logger="rag_foundry_worker.jobs.postgres")
    store = FakeStore()
    registry = JobRegistry()
    registry.register("offline", Handler())
    engine = PostgresJobEngine(store, registry, AllowGuard(), "offline-worker", clock=lambda: _NOW, poll_s=0.001)
    invalid = JobSpec(
        job_type="missing",
        scope=_SCOPE,
        payload={"value": 1},
        idempotency_key="invalid-job",
        run_at=_NOW,
        retry=RetryPolicy(max_attempts=1),
    )
    with pytest.raises(JobError) as exc:
        await engine.enqueue(invalid)
    assert exc.value.code == "job_type_unknown"
    assert "handler_error" not in JobError.CODES
    assert "job_handler_error" in JobError.CODES

    spec = invalid.model_copy(update={"job_type": "offline", "idempotency_key": "error-job"})
    created = await engine.enqueue(spec)
    stop = asyncio.Event()

    # Use a handler that asks the worker loop to stop before failing.
    class StoppingHandler:
        payload_model = Payload

        async def run(self, ctx, payload):
            stop.set()
            raise RuntimeError("private-password-value")

    registry._handlers["offline"] = StoppingHandler()
    await engine.run_worker(stop)
    result = await engine.get(created.job_id, _SCOPE)
    assert result.status is JobStatus.FAILED
    assert result.last_error_code == "job_handler_error"
    assert "private-password-value" not in caplog.text
    transition = next(record for record in caplog.records if record.message == "job transition persisted")
    assert (transition.job_id, transition.run_id, transition.attempt, transition.code) == (
        result.job_id,
        result.run_id,
        result.attempt,
        "job_handler_error",
    )


@run
async def test_retryable_guard_error_is_scheduled_for_retry():
    store = FakeStore()
    registry = JobRegistry()
    registry.register("offline", Handler())
    stop = asyncio.Event()

    class UnavailableGuard:
        async def check(self, scope):
            stop.set()
            raise JobError("job_store_unavailable")

    engine = PostgresJobEngine(store, registry, UnavailableGuard(), "offline-worker", clock=lambda: _NOW)
    spec = JobSpec(
        job_type="offline",
        scope=_SCOPE,
        payload={"value": 1},
        idempotency_key="retry-guard-job",
        run_at=_NOW,
        retry=RetryPolicy(max_attempts=3),
    )
    created = await engine.enqueue(spec)
    await engine.run_worker(stop)
    result = await engine.get(created.job_id, _SCOPE)
    assert result.status is JobStatus.RETRY_WAIT
    assert result.last_error_code == "job_store_unavailable"


@run
async def test_retryable_spec_load_error_is_scheduled_for_retry():
    store = FakeStore()
    registry = JobRegistry()
    registry.register("offline", Handler())
    engine = PostgresJobEngine(store, registry, AllowGuard(), "offline-worker", clock=lambda: _NOW)
    spec = JobSpec(
        job_type="offline",
        scope=_SCOPE,
        payload={"value": 1},
        idempotency_key="retry-spec-job",
        run_at=_NOW,
        retry=RetryPolicy(max_attempts=3),
    )
    created = await engine.enqueue(spec)
    record = (await store.claim("offline-worker", _NOW, engine.lease_s, 1))[0]

    original_get_spec = store.get_spec
    spec_loads = 0

    async def unavailable_spec(job_id):
        nonlocal spec_loads
        spec_loads += 1
        if spec_loads == 1:
            raise JobError("job_store_unavailable")
        return await original_get_spec(job_id)

    store.get_spec = unavailable_spec
    await engine._run_claimed(record, _Context(engine, record))
    result = await engine.get(created.job_id, _SCOPE)
    assert result.status is JobStatus.RETRY_WAIT
    assert result.last_error_code == "job_store_unavailable"
    assert spec_loads == 2


@run
async def test_cancelled_context_finishes_without_starting_handler():
    store = FakeStore()
    registry = JobRegistry()
    handler = Handler()
    registry.register("offline", handler)
    engine = PostgresJobEngine(store, registry, AllowGuard(), "offline-worker", clock=lambda: _NOW)
    spec = JobSpec(
        job_type="offline",
        scope=_SCOPE,
        payload={"value": 1},
        idempotency_key="pre-cancel-job",
        run_at=_NOW,
        retry=RetryPolicy(max_attempts=3),
    )
    created = await engine.enqueue(spec)
    record = await store.claim("offline-worker", _NOW, engine.lease_s, 1)
    context = _Context(engine, record[0])
    context.cancelled.set()
    await engine._run_claimed(record[0], context)
    assert await engine.get(created.job_id, _SCOPE) == store.record
    assert store.record.status is JobStatus.CANCELLED
    assert context._handler_task is None


@run
async def test_worker_loop_error_cancels_active_jobs():
    store = FakeStore()
    registry = JobRegistry()
    started = asyncio.Event()
    cancelled = asyncio.Event()

    class WaitingHandler:
        payload_model = Payload

        async def run(self, ctx, payload):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    registry.register("offline", WaitingHandler())
    spec = JobSpec(
        job_type="offline",
        scope=_SCOPE,
        payload={"value": 1},
        idempotency_key="worker-cleanup-job",
        run_at=_NOW,
        retry=RetryPolicy(max_attempts=3),
    )
    await store.insert_or_get(spec, _NOW)
    original_claim = store.claim
    claims = 0

    async def fail_after_claim(worker_id, now, lease_s, limit):
        nonlocal claims
        claims += 1
        if claims > 1:
            raise RuntimeError("worker loop failed")
        return await original_claim(worker_id, now, lease_s, limit)

    store.claim = fail_after_claim
    engine = PostgresJobEngine(store, registry, AllowGuard(), "offline-worker", clock=lambda: _NOW, poll_s=0.001)
    with pytest.raises(RuntimeError, match="worker loop failed"):
        await asyncio.wait_for(engine.run_worker(asyncio.Event()), timeout=1)
    assert started.is_set()
    assert cancelled.is_set()
    assert engine._active == {}
