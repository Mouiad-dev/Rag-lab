"""PostgreSQL integration coverage for the shared JobEngine contract."""

import asyncio
import functools
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel, SecretStr
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import CredentialBroker, FakeSandbox
from rag_foundry_worker.jobs.contract import JOB_ENGINE_CHECKS, CapabilityMissing, _Clock
from rag_foundry_worker.jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_worker.jobs.ports import JobContext, JobError
from rag_foundry_worker.jobs.postgres import PostgresJobEngine, SqlScopeGuard
from rag_foundry_worker.jobs.registry import JobRegistry
from sqlalchemy import text

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_storage.sql.database import create_database
    from rag_foundry_storage.sql.job_store import SqlJobStore
    from rag_foundry_storage.sql.migrate import run_migrations
    from rag_foundry_storage.sql.uow import ensure_local_scope

_SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)


def run(coro_fn):
    @functools.wraps(coro_fn)
    def wrapper(*args, **kwargs):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            return runner.run(coro_fn(*args, **kwargs))

    return wrapper


def _url():
    assert _URL
    return SecretStr(_URL)


@pytest.fixture(scope="module", autouse=True)
def migrated():
    run_migrations(_url(), "upgrade", "head")


async def _database():
    db = create_database(_url())
    await ensure_local_scope(db.uow, _SCOPE)
    return db


async def _clear(db):
    async with db.sessionmaker() as session, session.begin():
        await session.execute(
            text(
                "TRUNCATE scout_seen_keys, scout_proposals, scout_findings, scout_runs, job_events, job_schedules, jobs"
            )
        )


@run
async def test_shared_job_engine_checks(migrated, tmp_path):
    db = await _database()
    try:
        roots = iter(range(10_000))

        async def factory(registry, guard, clock, store):
            if store is None:
                await _clear(db)
                store = SqlJobStore(db)
            # One explicit test sandbox per engine; the contract shares engine_a's with engine_b itself.
            sandbox = FakeSandbox(tmp_path / f"sandbox-{next(roots)}", lambda *_: None, CredentialBroker(frozenset()))
            return PostgresJobEngine(
                store,
                registry,
                SqlScopeGuard(db) if guard.__class__.__name__ in ("_AllowGuard", "AllowGuard") else guard,
                "contract-worker",
                lease_s=30,
                poll_s=0.005,
                clock=clock,
                concurrency=2,
                sandbox=sandbox,
            )

        for check in JOB_ENGINE_CHECKS:
            try:
                await check(factory)
            except CapabilityMissing as exc:
                raise AssertionError(f"{check.__name__} unexpectedly lacks {exc.capability}") from exc
    finally:
        await db.dispose()


@run
async def test_two_engines_tick_one_schedule_once(migrated):
    db = await _database()
    try:
        await _clear(db)
        clock = _Clock()
        store = SqlJobStore(db)

        class Payload(BaseModel):
            value: int

        class Handler:
            payload_model = Payload

            async def run(self, ctx, payload):
                return None

        registry = JobRegistry()
        registry.register("concurrent-schedule", Handler())
        engine_a = PostgresJobEngine(store, registry, SqlScopeGuard(db), "schedule-a", poll_s=0.005, clock=clock)
        engine_b = PostgresJobEngine(store, registry, SqlScopeGuard(db), "schedule-b", poll_s=0.005, clock=clock)
        schedule = await engine_a.add_schedule(
            _SCOPE, job_type="concurrent-schedule", cron="* * * * *", payload={"value": 1}
        )
        clock.value = schedule["next_fire_at"]
        results = await asyncio.gather(engine_a.scheduler.tick(), engine_b.scheduler.tick())
        assert sum(results) == 1
        key = f"sched:{schedule['schedule_id']}:{schedule['next_fire_at'].isoformat()}"
        async with db.sessionmaker() as session:
            result = await session.execute(
                text(
                    "SELECT count(*) FROM jobs WHERE tenant_id=:tenant AND project_id=:project AND idempotency_key=:key"
                ),
                {"tenant": _SCOPE.tenant_id, "project": _SCOPE.project_id, "key": key},
            )
            assert result.scalar_one() == 1
    finally:
        await db.dispose()


@run
async def test_expired_lease_heartbeat_before_recovery_is_rejected(migrated):
    db = await _database()
    try:
        await _clear(db)
        store = SqlJobStore(db)
        spec = JobSpec(
            job_type="test_job",
            scope=_SCOPE,
            payload={"value": 1},
            idempotency_key=str(uuid.uuid4()),
            run_at=datetime(2026, 1, 1, tzinfo=UTC),
            retry=RetryPolicy(max_attempts=3),
        )
        await store.insert_or_get(spec)
        clock = _Clock()
        claimed = (await store.claim("old-worker", clock(), 2, 1))[0]
        clock.value += timedelta(seconds=3)
        with pytest.raises(JobError) as exc:
            await store.heartbeat(claimed.job_id, _SCOPE, "old-worker", clock(), 2)
        assert exc.value.code == "job_lease_lost"
        assert await store.get(claimed.job_id, _SCOPE) is not None
    finally:
        await db.dispose()


@run
async def test_scope_guard_rejects_unknown_project(migrated):
    db = await _database()
    try:
        unknown = Scope(
            tenant_id=_SCOPE.tenant_id,
            project_id="8a7b6c5d-4e3f-4a2b-9c1d-0e1f2a3b4c5d",
        )
        with pytest.raises(JobError) as exc:
            await SqlScopeGuard(db).check(unknown)
        assert exc.value.code == "scope_denied"
    finally:
        await db.dispose()


@run
async def test_cross_instance_cancel_does_not_retry(migrated):
    db = await _database()
    try:
        await _clear(db)
        clock = _Clock()
        store = SqlJobStore(db)
        started = asyncio.Event()

        class Model(BaseModel):
            value: int

        class WaitingHandler:
            payload_model = Model

            async def run(self, ctx, payload):
                started.set()
                await ctx.cancelled.wait()

        registry = JobRegistry()
        registry.register("cross-cancel", WaitingHandler())
        engine_a = PostgresJobEngine(store, registry, SqlScopeGuard(db), "cancel-worker-a", 0.3, 0.005, clock)
        engine_b = PostgresJobEngine(store, registry, SqlScopeGuard(db), "cancel-worker-b", 0.3, 0.005, clock)
        spec = JobSpec(
            job_type="cross-cancel",
            scope=_SCOPE,
            payload={"value": 1},
            idempotency_key=str(uuid.uuid4()),
            run_at=clock(),
            retry=RetryPolicy(max_attempts=3, backoff_s=0, backoff_factor=1, max_backoff_s=0),
        )
        created = await engine_a.enqueue(spec)
        stop = asyncio.Event()
        worker = asyncio.create_task(engine_a.run_worker(stop))
        await asyncio.wait_for(started.wait(), timeout=1)
        cancelled = await engine_b.cancel(created.job_id, _SCOPE)
        assert cancelled.status is JobStatus.RUNNING
        deadline = asyncio.get_running_loop().time() + 1
        while (await engine_a.get(created.job_id, _SCOPE)).status is not JobStatus.CANCELLED:
            if asyncio.get_running_loop().time() >= deadline:
                raise AssertionError("cross-instance cancellation did not finish")
            await asyncio.sleep(0.005)
        result = await engine_a.get(created.job_id, _SCOPE)
        assert result.status is JobStatus.CANCELLED
        assert result.attempt == 1
        stop.set()
        await worker
    finally:
        await db.dispose()


@run
async def test_expired_engine_lease_cancels_handler_and_recovers(migrated):
    db = await _database()
    try:
        await _clear(db)
        clock = _Clock()
        store = SqlJobStore(db)
        started = asyncio.Event()
        cancelled = asyncio.Event()

        class Model(BaseModel):
            value: int

        class WaitingHandler:
            payload_model = Model

            async def run(self, ctx, payload):
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise

        registry = JobRegistry()
        registry.register("lease-expiry", WaitingHandler())
        engine = PostgresJobEngine(store, registry, SqlScopeGuard(db), "lease-worker", 0.3, 0.005, clock)
        spec = JobSpec(
            job_type="lease-expiry",
            scope=_SCOPE,
            payload={"value": 1},
            idempotency_key=str(uuid.uuid4()),
            run_at=clock(),
            retry=RetryPolicy(max_attempts=3, backoff_s=0, backoff_factor=1, max_backoff_s=0),
        )
        created = await engine.enqueue(spec)
        stop = asyncio.Event()
        worker = asyncio.create_task(engine.run_worker(stop))
        await asyncio.wait_for(started.wait(), timeout=1)
        clock.value += timedelta(seconds=1)
        await asyncio.wait_for(cancelled.wait(), timeout=1)
        running = await engine.get(created.job_id, _SCOPE)
        assert running.status is JobStatus.RUNNING
        async with db.sessionmaker() as session:
            finished = await session.execute(
                text("SELECT count(*) FROM job_events WHERE job_id=:id AND kind='finished'"),
                {"id": created.job_id},
            )
            assert finished.scalar_one() == 0
        stop.set()
        await worker
        assert await engine.recover() == 1
        recovered = await engine.get(created.job_id, _SCOPE)
        assert recovered.status is JobStatus.RETRY_WAIT
    finally:
        await db.dispose()


@run
async def test_worker_crash_recovery_and_two_workers_do_not_double_run(migrated):
    db = await _database()
    try:
        await _clear(db)
        clock = _Clock()
        store = SqlJobStore(db)
        calls = 0

        class WorkerLost(BaseException):
            pass

        async def crash_once(ctx: JobContext, payload):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise WorkerLost()

        class Payload:
            pass

        from pydantic import BaseModel, ConfigDict

        class Model(BaseModel):
            model_config = ConfigDict(extra="forbid")
            value: int

        class Handler:
            payload_model = Model

            async def run(self, ctx, payload):
                await crash_once(ctx, payload)

        registry = JobRegistry()
        registry.register("recovery", Handler())
        engine_a = PostgresJobEngine(store, registry, SqlScopeGuard(db), "worker-a", 5, 0.005, clock)
        spec = JobSpec(
            job_type="recovery",
            scope=_SCOPE,
            payload={"value": 1},
            idempotency_key=str(uuid.uuid4()),
            run_at=clock(),
            retry=RetryPolicy(max_attempts=3, backoff_s=0, backoff_factor=1, max_backoff_s=0),
        )
        created = await engine_a.enqueue(spec)
        with pytest.raises(WorkerLost):
            await engine_a.run_worker(asyncio.Event())
        running = await engine_a.get(created.job_id, _SCOPE)
        assert running.status is JobStatus.RUNNING and calls == 1

        clock.value += timedelta(seconds=6)
        engine_b = PostgresJobEngine(store, registry, SqlScopeGuard(db), "worker-b", 5, 0.005, clock)
        assert await engine_b.recover() == 1
        stop = asyncio.Event()
        worker = asyncio.create_task(engine_b.run_worker(stop))
        deadline = asyncio.get_running_loop().time() + 2
        while (await engine_b.get(created.job_id, _SCOPE)).status is not JobStatus.SUCCEEDED:
            if asyncio.get_running_loop().time() >= deadline:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                raise AssertionError("recovered job did not succeed")
            await asyncio.sleep(0.005)
        stop.set()
        await worker
        assert calls == 2

        await _clear(db)
        started = asyncio.Event()
        complete = asyncio.Event()
        runs = 0

        async def once(ctx: JobContext, payload):
            nonlocal runs
            runs += 1
            started.set()
            await complete.wait()

        class OnceHandler:
            payload_model = Model

            async def run(self, ctx, payload):
                await once(ctx, payload)

        concurrent_registry = JobRegistry()
        concurrent_registry.register("once", OnceHandler())
        concurrent_spec = spec.model_copy(update={"job_type": "once", "idempotency_key": str(uuid.uuid4())})
        first = PostgresJobEngine(store, concurrent_registry, SqlScopeGuard(db), "worker-one", 5, 0.005, clock)
        second = PostgresJobEngine(store, concurrent_registry, SqlScopeGuard(db), "worker-two", 5, 0.005, clock)
        record = await first.enqueue(concurrent_spec)
        first_stop, second_stop = asyncio.Event(), asyncio.Event()
        first_task = asyncio.create_task(first.run_worker(first_stop))
        second_task = asyncio.create_task(second.run_worker(second_stop))
        await asyncio.wait_for(started.wait(), timeout=1)
        await asyncio.sleep(0.05)
        assert runs == 1
        complete.set()
        deadline = asyncio.get_running_loop().time() + 1
        while (await first.get(record.job_id, _SCOPE)).status is not JobStatus.SUCCEEDED:
            if asyncio.get_running_loop().time() >= deadline:
                raise AssertionError("concurrent job did not finish")
            await asyncio.sleep(0.005)
        first_stop.set()
        second_stop.set()
        await asyncio.gather(first_task, second_task)
        assert runs == 1
    finally:
        await db.dispose()
