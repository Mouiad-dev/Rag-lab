import asyncio
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, ConfigDict
from rag_foundry_domain.documents import Scope
from rag_foundry_worker.jobs.contract import JOB_ENGINE_CHECKS
from rag_foundry_worker.jobs.memory import InMemoryJobEngine, InMemoryJobStore
from rag_foundry_worker.jobs.models import JobSpec
from rag_foundry_worker.jobs.ports import JobContext, JobError
from rag_foundry_worker.jobs.registry import JobRegistry

SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


class Handler:
    payload_model = Payload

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
    return InMemoryJobEngine(registry, guard, clock, store if store is not None else InMemoryJobStore())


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
            await check(engine_factory)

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
