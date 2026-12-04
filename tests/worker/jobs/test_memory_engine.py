import asyncio
import tempfile
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, ConfigDict
from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.models import JobSpec, JobStatus
from rag_foundry_jobs.ports import JobContext, JobError
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_sandbox import CredentialBroker, FakeSandbox, SandboxError, SandboxSpec
from rag_foundry_worker.jobs.contract import JOB_ENGINE_CHECKS, CapabilityMissing
from rag_foundry_worker.jobs.memory import InMemoryJobEngine, InMemoryJobStore
from rag_foundry_worker.jobs.postgres import PostgresJobEngine

SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


class Handler:
    payload_model = Payload
    needs_sandbox = None

    def __init__(self) -> None:
        self.calls = 0

    async def run(self, ctx: JobContext, payload: Payload) -> None:
        self.calls += 1


class Guard:
    async def check(self, scope: Scope) -> None:
        return None


class Clock:
    def __call__(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=UTC)


async def engine_factory(registry, guard, clock, store=None):
    sandbox = FakeSandbox(
        tempfile.mkdtemp(prefix="rag-foundry-contract-"), lambda *_: None, CredentialBroker(frozenset())
    )
    return InMemoryJobEngine(
        registry, guard, clock, store if store is not None else InMemoryJobStore(), sandbox=sandbox
    )


def make_spec(payload: dict | None = None, job_type: str = "known") -> JobSpec:
    return JobSpec(
        job_type=job_type,
        scope=SCOPE,
        payload={"value": 1} if payload is None else payload,
        idempotency_key="request-1",
        run_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_all_shared_job_engine_contract_checks_pass() -> None:
    async def run_checks() -> None:
        for check in JOB_ENGINE_CHECKS:
            try:
                await check(engine_factory)
            except CapabilityMissing as exc:
                raise AssertionError(f"{check.__name__} unexpectedly lacks {exc.capability}") from exc

    asyncio.run(run_checks())


def test_unknown_job_type_is_explicit_and_has_registered_code() -> None:
    async def run() -> None:
        registry = JobRegistry()
        engine = InMemoryJobEngine(registry, Guard(), Clock())
        with pytest.raises(JobError) as raised:
            await engine.enqueue(make_spec(job_type="missing"))
        assert raised.value.code == "job_type_unknown"
        assert raised.value.code in JobError.CODES
        assert str(raised.value) == "job_type_unknown"

    asyncio.run(run())


@pytest.mark.parametrize(
    "payload",
    [
        {"nested": {"accessToken": "value", "value": 1}},
        {"items": [{"cookie_jar": "value"}], "value": 1},
        {"value": 1, "primary_dsn": "value"},
    ],
)
def test_secret_like_payload_keys_are_rejected_recursively(payload: dict) -> None:
    async def run() -> None:
        registry = JobRegistry()
        registry.register("known", Handler())
        engine = InMemoryJobEngine(registry, Guard(), Clock())
        with pytest.raises(JobError) as raised:
            await engine.enqueue(make_spec(payload))
        assert raised.value.code == "payload_secret_key"
        assert raised.value.code in JobError.CODES

    asyncio.run(run())


def test_payload_is_validated_at_enqueue() -> None:
    async def run() -> None:
        registry = JobRegistry()
        registry.register("known", Handler())
        engine = InMemoryJobEngine(registry, Guard(), Clock())
        with pytest.raises(JobError) as raised:
            await engine.enqueue(make_spec({"unexpected": 1}))
        assert raised.value.code == "job_payload_invalid"

    asyncio.run(run())


def test_invalid_payload_model_is_checked_again_when_claimed() -> None:
    async def run() -> None:
        registry = JobRegistry()
        handler = Handler()
        registry.register("known", handler)
        engine = InMemoryJobEngine(registry, Guard(), Clock())
        record = await engine.enqueue(make_spec())
        spec = engine.store.specs[record.job_id]
        engine.store.specs[record.job_id] = spec.model_copy(update={"payload": {"unexpected": 1}})
        stop = asyncio.Event()
        worker = asyncio.create_task(engine.run_worker(stop))
        deadline = asyncio.get_running_loop().time() + 0.2
        while (await engine.get(record.job_id, SCOPE)).status.value != "failed":
            if asyncio.get_running_loop().time() >= deadline:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                raise AssertionError("claim-time payload validation did not fail the job")
            await asyncio.sleep(0.005)
        stop.set()
        await worker
        assert handler.calls == 0

    asyncio.run(run())


def test_recover_reaps_crashed_sandbox_before_retry(tmp_path) -> None:
    async def run() -> None:
        handler = Handler()
        handler.needs_sandbox = SandboxSpec()
        registry = JobRegistry()
        registry.register("known", handler)
        sandbox = FakeSandbox(tmp_path / "sandbox", lambda *_: None, CredentialBroker(frozenset()))
        engine = InMemoryJobEngine(registry, Guard(), Clock(), sandbox=sandbox)
        created = await engine.enqueue(make_spec())
        running = await engine._claim_one()
        assert running is not None
        handle = await sandbox.create(f"{running.run_id}:{running.attempt}", SCOPE, handler.needs_sandbox)
        engine.store.sandbox_refs[created.job_id] = {"backend_id": handle.backend_id, "sandbox_id": handle.sandbox_id}
        engine.store.records[created.job_id] = running.model_copy(
            update={"heartbeat_at": datetime(2025, 12, 31, 23, 59, tzinfo=UTC)}
        )
        assert await engine.recover() == 1
        assert list(sandbox.root.iterdir()) == []
        assert engine.store.records[created.job_id].status.value == "queued"
        assert await engine._claim_one() is not None

    asyncio.run(run())


def test_reap_failure_stays_retry_wait_and_blocks_new_attempt(tmp_path) -> None:
    async def run() -> None:
        handler = Handler()
        handler.needs_sandbox = SandboxSpec()
        registry = JobRegistry()
        registry.register("known", handler)
        sandbox = FakeSandbox(tmp_path / "sandbox", lambda *_: None, CredentialBroker(frozenset()))
        engine = InMemoryJobEngine(registry, Guard(), Clock(), sandbox=sandbox)
        created = await engine.enqueue(make_spec())
        running = await engine._claim_one()
        assert running is not None

        async def fail_reap(run_id, scope):
            raise SandboxError("reap_failed")

        sandbox.reap_run = fail_reap
        engine.store.records[created.job_id] = running.model_copy(
            update={"heartbeat_at": datetime(2025, 12, 31, 23, 59, tzinfo=UTC)}
        )
        assert await engine.recover() == 1
        result = engine.store.records[created.job_id]
        assert result.status.value == "retry_wait" and result.last_error_code == "reap_failed"
        assert await engine._claim_one() is None

    asyncio.run(run())


def test_postgres_recovery_transitions_only_reaped_rows(tmp_path) -> None:
    async def run() -> None:
        handler = Handler()
        handler.needs_sandbox = SandboxSpec()
        registry = JobRegistry()
        registry.register("known", handler)
        memory = InMemoryJobEngine(registry, Guard(), Clock())
        first_spec = make_spec()
        second_spec = first_spec.model_copy(update={"idempotency_key": "request-2"})
        first = await memory.enqueue(first_spec)
        second = await memory.enqueue(second_spec)
        first_running = await memory._claim_one()
        second_running = await memory._claim_one()
        assert first_running is not None and second_running is not None

        class Store:
            specs = {first.job_id: first_spec, second.job_id: second_spec}
            records = {record.job_id: record for record in (first_running, second_running)}

            async def expired_with_sandbox(self, now, limit):
                assert limit == 4
                # The first failed row occupies this bounded page; later rows were not reaped.
                return [(self.records[first.job_id], {})]

            async def get_spec(self, job_id):
                return self.specs[job_id]

            async def mark_reap_failed(self, record, now):
                self.records[record.job_id] = record.model_copy(
                    update={"status": "retry_wait", "last_error_code": "reap_failed"}
                )

            async def fail_recovery(self, record, now, code):
                raise AssertionError("sandbox is configured")

            async def take_expired(self, now, limit, ids):
                assert ids == []
                return []

        async def fail_reap(run_id, scope):
            raise SandboxError("reap_failed")

        sandbox = FakeSandbox(tmp_path / "postgres-sandbox", lambda *_: None, CredentialBroker(frozenset()))
        sandbox.reap_run = fail_reap
        store = Store()
        engine = PostgresJobEngine(store, registry, Guard(), "worker", clock=Clock(), concurrency=1, sandbox=sandbox)
        assert await engine.recover() == 0
        assert store.records[second.job_id].status is JobStatus.RUNNING
        assert store.records[second.job_id].last_error_code is None

    asyncio.run(run())


def _list_spec(scope, key, n):
    return JobSpec(
        job_type="test_job",
        scope=scope,
        payload={"value": n},
        idempotency_key=key,
        run_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_list_orders_newest_first_pages_and_scopes() -> None:
    asyncio.run(_test_list_orders_newest_first_pages_and_scopes())


async def _test_list_orders_newest_first_pages_and_scopes() -> None:
    registry = JobRegistry()
    registry.register("test_job", Handler())
    engine = InMemoryJobEngine(registry, Guard(), Clock())
    other = Scope(tenant_id=SCOPE.tenant_id, project_id="9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d")
    ids = []
    for n, scope in enumerate((SCOPE, SCOPE, other, SCOPE)):
        record = await engine.enqueue(_list_spec(scope, f"k{n}", n))
        stamp = datetime(2026, 1, 1, 0, n, tzinfo=UTC)
        engine.store.records[record.job_id] = record.model_copy(update={"created_at": stamp})
        ids.append(record.job_id)
    rows = await engine.list(SCOPE, limit=10, before=None)
    assert [r.record.job_id for r in rows] == [ids[3], ids[1], ids[0]]
    assert {r.job_type for r in rows} == {"test_job"}
    paged = await engine.list(SCOPE, limit=1, before=rows[0].record.created_at)
    assert [r.record.job_id for r in paged] == [ids[1]]


def test_cancel_finished_job_returns_it_unchanged() -> None:
    asyncio.run(_test_cancel_finished_job_returns_it_unchanged())


async def _test_cancel_finished_job_returns_it_unchanged() -> None:
    registry = JobRegistry()
    registry.register("test_job", Handler())
    engine = InMemoryJobEngine(registry, Guard(), Clock())
    record = await engine.enqueue(_list_spec(SCOPE, "done", 1))
    done = record.model_copy(update={"status": JobStatus.SUCCEEDED})
    engine.store.records[record.job_id] = done
    assert await engine.cancel(record.job_id, SCOPE) == done
