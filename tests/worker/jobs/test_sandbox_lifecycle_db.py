"""A killed worker leaves durable sandbox ownership for a replacement to reap."""

import asyncio
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel, SecretStr
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import CredentialBroker, FakeSandbox, SandboxSpec
from rag_foundry_worker.jobs.ports import JobContext
from rag_foundry_worker.jobs.postgres import PostgresJobEngine, SqlScopeGuard
from rag_foundry_worker.jobs.registry import JobRegistry

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_storage.sql.database import create_database
    from rag_foundry_storage.sql.job_store import SqlJobStore
    from rag_foundry_storage.sql.migrate import run_migrations


class Payload(BaseModel):
    value: int


class RetryHandler:
    payload_model = Payload
    needs_sandbox = SandboxSpec()

    def __init__(self, done: asyncio.Event):
        self.done = done
        self.calls = 0

    async def run(self, ctx: JobContext, payload: Payload):
        assert ctx.sandbox is not None
        self.calls += 1
        if ctx.attempt > 1:
            self.done.set()


def test_child_worker_crash_is_reaped_before_retry(tmp_path):
    run_migrations(SecretStr(_URL), "upgrade", "head")
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        runner.run(_child_worker_crash_is_reaped_before_retry(tmp_path))


def test_take_expired_does_not_transition_ids_not_reaped():
    run_migrations(SecretStr(_URL), "upgrade", "head")
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        runner.run(_take_expired_does_not_transition_ids_not_reaped())


async def _take_expired_does_not_transition_ids_not_reaped():
    from rag_foundry_storage.sql.database import create_database
    from rag_foundry_storage.sql.job_store import SqlJobStore
    from rag_foundry_storage.sql.uow import ensure_local_scope
    from rag_foundry_worker.jobs.models import JobSpec, JobStatus, RetryPolicy

    db = create_database(SecretStr(_URL))
    scope = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
    now = datetime.now(UTC)
    try:
        await ensure_local_scope(db.uow, scope)
        store = SqlJobStore(db)
        records = []
        for index in range(2):
            record = await store.insert_or_get(
                JobSpec(
                    job_type="fenced-recovery-test",
                    scope=scope,
                    payload={"value": index},
                    idempotency_key=f"fenced-{uuid.uuid4()}",
                    run_at=now,
                    retry=RetryPolicy(max_attempts=2, backoff_s=0, backoff_factor=1, max_backoff_s=0),
                ),
                now=now,
            )
            records.append(record)
        claimed = await store.claim("fenced-worker", now, 1, 2)
        assert len(claimed) == 2
        reaped = claimed[0]
        skipped = claimed[1]
        transitioned = await store.take_expired(
            now + timedelta(seconds=2),
            2,
            [(reaped.job_id, reaped.attempt, reaped.run_id)],
        )
        assert [item.job_id for item in transitioned] == [reaped.job_id]
        skipped_after = await store.get(skipped.job_id, scope)
        assert skipped_after is not None and skipped_after.status is JobStatus.RUNNING
    finally:
        await db.dispose()


async def _child_worker_crash_is_reaped_before_retry(tmp_path):
    scope = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
    root = Path(__file__).resolve().parents[3]
    sandbox_root = tmp_path / "sandbox-root"
    signal = tmp_path / "created"
    job_file = tmp_path / "job-id"
    env = os.environ.copy()
    child_code = f"""
import asyncio, sys
from datetime import UTC, datetime
from pathlib import Path
sys.path[:0] = {
        [
            str(root / "packages/domain/src"),
            str(root / "packages/storage/src"),
            str(root / "packages/sandbox/src"),
            str(root / "apps/worker/src"),
        ]!r
    }
from pydantic import BaseModel
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import SandboxSpec
from rag_foundry_worker.jobs.models import JobSpec, RetryPolicy
from rag_foundry_worker.jobs.postgres import PostgresJobEngine, SqlScopeGuard
from rag_foundry_worker.jobs.registry import JobRegistry
from rag_foundry_storage.sql.database import create_database
from rag_foundry_storage.sql.job_store import SqlJobStore
from rag_foundry_storage.sql.uow import ensure_local_scope
class Payload(BaseModel): value: int
class Handler:
    payload_model = Payload
    needs_sandbox = SandboxSpec()
    async def run(self, ctx, payload):
        Path({str(signal)!r}).write_text('created')
        await asyncio.Event().wait()
async def main():
    db = create_database(__import__('pydantic').SecretStr({str(_URL)!r}))
    scope = Scope(tenant_id={scope.tenant_id!r}, project_id={scope.project_id!r})
    await ensure_local_scope(db.uow, scope)
    registry = JobRegistry(); registry.register('crash-job', Handler())
    engine = PostgresJobEngine(SqlJobStore(db), registry, SqlScopeGuard(db), 'crash-child', lease_s=0.2,
                               poll_s=0.01, sandbox=__import__('rag_foundry_sandbox').FakeSandbox(
                                   Path({str(sandbox_root)!r}), lambda *_: None,
                                   __import__('rag_foundry_sandbox').CredentialBroker(frozenset())))
    record = await engine.enqueue(JobSpec(job_type='crash-job', scope=scope, payload={{'value': 1}},
        idempotency_key={str(uuid.uuid4())!r}, run_at=datetime.now(UTC),
        retry=RetryPolicy(max_attempts=2, backoff_s=0, backoff_factor=1, max_backoff_s=0)))
    Path({str(job_file)!r}).write_text(record.job_id)
    await engine.run_worker(asyncio.Event())
asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == 'win32' else None)
"""
    child = subprocess.Popen([sys.executable, "-I", "-c", child_code], env=env)
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not signal.exists():
            if child.poll() is not None:
                pytest.fail(f"child exited before sandbox creation (code {child.returncode})")
            await asyncio.sleep(0.05)
        assert signal.exists(), "child did not create its sandbox"
        owners = list(sandbox_root.glob("*.owner"))
        assert len(owners) == 1 and len(owners[0].stem) == 32
        assert all(char in "0123456789abcdef" for char in owners[0].stem)
        assert (sandbox_root / owners[0].stem).is_dir()
        job_id = job_file.read_text()
        child.kill()
        child.wait(timeout=10)
        await asyncio.sleep(0.3)

        db = create_database(SecretStr(_URL))
        try:
            done = asyncio.Event()
            handler = RetryHandler(done)
            registry = JobRegistry()
            registry.register("crash-job", handler)
            sandbox = FakeSandbox(sandbox_root, lambda *_: None, CredentialBroker(frozenset()))
            engine = PostgresJobEngine(
                SqlJobStore(db),
                registry,
                SqlScopeGuard(db),
                "crash-parent",
                lease_s=0.2,
                poll_s=0.01,
                sandbox=sandbox,
            )
            assert await engine.recover() == 1
            assert list(sandbox.root.iterdir()) == []
            stop = asyncio.Event()
            worker = asyncio.create_task(engine.run_worker(stop))
            await asyncio.wait_for(done.wait(), timeout=10)
            stop.set()
            await worker
            result = await engine.get(job_id, scope)
            assert result.attempt == 2 and result.status.value == "succeeded"
            assert handler.calls == 1
            assert list(sandbox.root.iterdir()) == []
        finally:
            await db.dispose()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
