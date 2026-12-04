import asyncio
import functools
import tempfile
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, ConfigDict
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import CredentialBroker, FakeSandbox
from rag_foundry_worker.jobs.memory import InMemoryJobEngine, InMemoryJobStore
from rag_foundry_worker.jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_worker.jobs.ports import JobError
from rag_foundry_worker.jobs.registry import JobRegistry, handler_timeout_s, run_handler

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

    def __init__(self, run, timeout_s=None) -> None:
        self._run = run
        if timeout_s is not None:
            self.timeout_s = timeout_s

    async def run(self, ctx, payload) -> None:
        await self._run(ctx, payload)


class Guard:
    async def check(self, scope: Scope) -> None:
        return None


class Clock:
    def __call__(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=UTC)


def sync_test(fn):
    @functools.wraps(fn)
    def wrapper():
        asyncio.run(fn())

    return wrapper


async def hang(ctx, payload) -> None:
    await asyncio.Event().wait()


def test_handler_without_timeout_has_none() -> None:
    assert handler_timeout_s(Handler(hang)) is None
    assert handler_timeout_s(Handler(hang, 1.5)) == 1.5


@pytest.mark.parametrize("bad", [0, -1, 0.0, float("inf"), float("nan"), True, "5"])
def test_register_rejects_invalid_timeout(bad) -> None:
    handler = Handler(hang)
    handler.timeout_s = bad
    with pytest.raises(ValueError):
        JobRegistry().register("known", handler)


def test_register_accepts_valid_timeout() -> None:
    JobRegistry().register("known", Handler(hang, 0.5))
    JobRegistry().register("known", Handler(hang, 3))


def test_job_timeout_code_is_registered() -> None:
    assert "job_timeout" in JobError.CODES
    assert JobError("job_timeout").code == "job_timeout"


@sync_test
async def test_wrapper_without_timeout_just_runs() -> None:
    ran = []

    async def run(ctx, payload) -> None:
        ran.append(1)

    await run_handler(Handler(run), None, None, None)
    assert ran == [1]


@sync_test
async def test_wrapper_expiry_raises_job_timeout() -> None:
    with pytest.raises(JobError) as raised:
        await run_handler(Handler(hang), None, None, 0.02)
    assert raised.value.code == "job_timeout" and raised.value.retryable


@sync_test
async def test_wrapper_swallowed_cancellation_is_still_timeout() -> None:
    async def swallow(ctx, payload) -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return None

    with pytest.raises(JobError) as raised:
        await run_handler(Handler(swallow), None, None, 0.02)
    assert raised.value.code == "job_timeout"


@sync_test
async def test_wrapper_handlers_own_timeout_error_propagates() -> None:
    async def own(ctx, payload) -> None:
        raise TimeoutError

    with pytest.raises(TimeoutError):
        await run_handler(Handler(own), None, None, 5.0)


@sync_test
async def test_wrapper_fast_handler_succeeds() -> None:
    async def quick(ctx, payload) -> None:
        return None

    await run_handler(Handler(quick), None, None, 5.0)


@sync_test
async def test_memory_engine_timeout_then_retry_wait() -> None:
    registry = JobRegistry()
    registry.register("known", Handler(hang, 0.02))
    sandbox = FakeSandbox(
        tempfile.mkdtemp(prefix="rag-foundry-timeout-"), lambda *_: None, CredentialBroker(frozenset())
    )
    engine = InMemoryJobEngine(registry, Guard(), Clock(), InMemoryJobStore(), sandbox=sandbox)
    record = await engine.enqueue(
        JobSpec(
            job_type="known",
            scope=SCOPE,
            payload={"value": 1},
            idempotency_key="t-1",
            run_at=datetime(2026, 1, 1, tzinfo=UTC),
            retry=RetryPolicy(max_attempts=2, backoff_s=5, backoff_factor=1, max_backoff_s=5),
        )
    )
    stop = asyncio.Event()
    worker = asyncio.create_task(engine.run_worker(stop))
    deadline = asyncio.get_running_loop().time() + 2.0
    result = await engine.get(record.job_id, SCOPE)
    while result.status is not JobStatus.RETRY_WAIT:
        assert asyncio.get_running_loop().time() < deadline, "job did not reach retry_wait"
        await asyncio.sleep(0.01)
        result = await engine.get(record.job_id, SCOPE)
    stop.set()
    await asyncio.wait_for(worker, timeout=2.0)
    assert result.last_error_code == "job_timeout" and result.attempt == 1
