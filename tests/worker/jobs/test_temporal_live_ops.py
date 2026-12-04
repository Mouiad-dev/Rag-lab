from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import CredentialBroker, FakeSandbox
from rag_foundry_worker.jobs.temporal import create_temporal_engine

pytestmark = pytest.mark.temporal


def _address() -> str:
    if os.environ.get("RAG_TEMPORAL_TESTS") != "1":
        pytest.skip("set RAG_TEMPORAL_TESTS=1 and RAG_TEMPORAL_ADDRESS to use an existing Temporal server")
    address = os.environ.get("RAG_TEMPORAL_ADDRESS")
    if not address:
        pytest.skip("RAG_TEMPORAL_TESTS=1 requires RAG_TEMPORAL_ADDRESS for an existing Temporal server")
    return address


class _Payload(BaseModel):
    value: str


class _AllowGuard:
    async def check(self, scope: Scope) -> None:
        return None


def _clock() -> datetime:
    return datetime.now(UTC)


def _new_scope() -> Scope:
    return Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))


def _sandbox(root: Path) -> FakeSandbox:
    return FakeSandbox(root, lambda *_: None, CredentialBroker(frozenset()))


def test_schedule_fires_then_disable_stops() -> None:
    address = _address()
    asyncio.run(_schedule_fires_then_disable_stops(address))


async def _schedule_fires_then_disable_stops(address: str) -> None:
    from rag_foundry_worker.jobs.registry import JobRegistry

    calls: list[str] = []
    fired = asyncio.Event()

    class Handler:
        payload_model = _Payload

        async def run(self, ctx, payload) -> None:
            calls.append(payload.value)
            fired.set()

    registry = JobRegistry()
    registry.register("live-schedule", Handler())
    engine = await create_temporal_engine(
        registry,
        _AllowGuard(),
        _clock,
        address=address,
        task_queue=f"rag-live-schedule-{uuid.uuid4().hex}",
    )
    scope = _new_scope()
    payload = {"value": uuid.uuid4().hex}
    schedule = await engine.add_schedule(scope, job_type="live-schedule", cron="* * * * *", payload=payload)
    schedule_id = schedule["schedule_id"]
    handle = engine.client.get_schedule_handle(schedule_id)
    stop = asyncio.Event()
    worker = asyncio.create_task(engine.run_worker(stop))
    started = time.monotonic()
    try:
        await asyncio.sleep(1)  # let the worker begin polling
        await handle.trigger()
        await asyncio.wait_for(fired.wait(), timeout=20)
        fire_s = time.monotonic() - started
        await engine.disable_schedule(schedule_id, scope)
        after_disable = len(calls)  # one fire already in flight may still land
        description = await handle.describe()
        assert description.schedule.state.paused is True
        await asyncio.sleep(5)
        settled = len(calls)
        assert settled <= after_disable + 1
        now = datetime.now(UTC)
        next_minute = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        wait_s = (next_minute + timedelta(seconds=15) - now).total_seconds()
        assert wait_s <= 75
        await asyncio.sleep(wait_s)
        assert len(calls) == settled, "handler ran after the schedule was disabled and settled"
        print(
            f"OUTCOME schedule: first_fire_s={fire_s:.1f} calls_at_disable={after_disable} "
            f"calls_settled={settled} calls_final={len(calls)} waited_past_boundary_s={wait_s:.1f}"
        )
    finally:
        try:
            await handle.delete()
        except Exception:
            pass
        stop.set()
        await asyncio.wait_for(worker, timeout=30)


def test_killed_worker_job_finishes_on_new_worker_and_reaps(tmp_path) -> None:
    address = _address()
    asyncio.run(_killed_worker_job_finishes_on_new_worker_and_reaps(address, tmp_path))


async def _killed_worker_job_finishes_on_new_worker_and_reaps(address: str, tmp_path: Path) -> None:
    from rag_foundry_worker.jobs.registry import JobRegistry

    repo = Path(__file__).resolve().parents[3]
    root = tmp_path / "sandbox-root"
    signal = tmp_path / "created"
    job_file = tmp_path / "job-id"
    task_queue = f"rag-live-crash-{uuid.uuid4().hex}"
    scope = _new_scope()
    key = uuid.uuid4().hex
    paths = [
        str(repo / "packages/domain/src"),
        str(repo / "packages/sandbox/src"),
        str(repo / "apps/worker/src"),
    ]
    child_code = f"""
import asyncio, sys
from datetime import UTC, datetime
from pathlib import Path
sys.path[:0] = {paths!r}
from pydantic import BaseModel
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import CredentialBroker, FakeSandbox, SandboxSpec
from rag_foundry_worker.jobs.models import JobSpec, RetryPolicy
from rag_foundry_worker.jobs.registry import JobRegistry
from rag_foundry_worker.jobs.temporal import create_temporal_engine
class Payload(BaseModel): value: str
class Guard:
    async def check(self, scope): return None
class Handler:
    payload_model = Payload
    needs_sandbox = SandboxSpec()
    async def run(self, ctx, payload):
        Path({str(signal)!r}).write_text('created')
        await asyncio.Event().wait()
async def main():
    registry = JobRegistry(); registry.register('live-crash', Handler())
    scope = Scope(tenant_id={scope.tenant_id!r}, project_id={scope.project_id!r})
    engine = await create_temporal_engine(
        registry, Guard(), lambda: datetime.now(UTC), address={address!r}, task_queue={task_queue!r},
        lease_timeout_s=3,
        sandbox=FakeSandbox(Path({str(root)!r}), lambda *_: None, CredentialBroker(frozenset())))
    record = await engine.enqueue(JobSpec(job_type='live-crash', scope=scope, payload={{'value': 'x'}},
        idempotency_key={key!r}, run_at=datetime.now(UTC),
        retry=RetryPolicy(max_attempts=2, backoff_s=1, backoff_factor=1, max_backoff_s=1)))
    Path({str(job_file)!r}).write_text(record.job_id)
    await engine.run_worker(asyncio.Event())
asyncio.run(main())
"""
    child = subprocess.Popen([sys.executable, "-I", "-c", child_code])
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not signal.exists():
            if child.poll() is not None:
                pytest.fail(f"child exited before the handler started (code {child.returncode})")
            await asyncio.sleep(0.1)
        assert signal.exists(), "child handler did not start"
        workspaces = [p for p in root.iterdir() if p.is_dir()]
        assert len(workspaces) == 1
        job_id = job_file.read_text()
        child.kill()
        child.wait(timeout=10)
        killed_at = time.monotonic()

        attempts: list[int] = []

        class Handler:
            payload_model = _Payload

            async def run(self, ctx, payload) -> None:
                attempts.append(ctx.attempt)

        registry = JobRegistry()
        registry.register("live-crash", Handler())
        engine = await create_temporal_engine(
            registry,
            _AllowGuard(),
            _clock,
            address=address,
            task_queue=task_queue,
            lease_timeout_s=3,
            sandbox=_sandbox(root),
        )
        stop = asyncio.Event()
        worker = asyncio.create_task(engine.run_worker(stop))
        try:
            end = time.monotonic() + 3 + 30
            record = await engine.get(job_id, scope)
            while record.status.value != "succeeded" and time.monotonic() < end:
                await asyncio.sleep(0.5)
                record = await engine.get(job_id, scope)
            took = time.monotonic() - killed_at
            assert record.status.value == "succeeded", record.status
            # A closed workflow reports its final attempt from the history (P8.6-06 fix), matching ctx.attempt.
            assert attempts == [2]
            assert record.attempt == 2
            assert list(root.iterdir()) == []
            print(
                f"OUTCOME crash: status={record.status.value} record_attempt={record.attempt} "
                f"handler_attempts={attempts} recovery_s={took:.1f} root_empty=True"
            )
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
