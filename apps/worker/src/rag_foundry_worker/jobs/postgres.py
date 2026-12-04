"""PostgreSQL-backed, at-least-once job execution.

Handlers must be idempotent because a worker can lose its lease after doing work
but before persisting completion.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import sandbox_run
from rag_foundry_sandbox.errors import SandboxError
from rag_foundry_sandbox.ports import Sandbox, SandboxHandle
from rag_foundry_storage.sql.database import Database
from rag_foundry_storage.sql.job_store import SqlJobStore
from sqlalchemy import text

from rag_foundry_worker.jobs.cron import next_after
from rag_foundry_worker.jobs.models import JobRecord, JobSpec, JobStatus
from rag_foundry_worker.jobs.ports import JobContext, JobEngine, JobError, ScopeGuard
from rag_foundry_worker.jobs.registry import JobRegistry, handler_timeout_s, payload_hash, run_handler
from rag_foundry_worker.jobs.scheduler import Scheduler

_LOG = logging.getLogger(__name__)


class SqlScopeGuard:
    """Allow a job only while its tenant/project pair exists in projects."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def check(self, scope: Scope) -> None:
        try:
            async with self._db.uow(read_only=True) as uow:
                result = await uow.session.execute(
                    text("SELECT 1 FROM projects WHERE tenant_id=:tenant_id AND id=:project_id"),
                    {"tenant_id": scope.tenant_id, "project_id": scope.project_id},
                )
                if result.first() is None:
                    raise JobError("scope_denied", retryable=False)
        except JobError:
            raise
        except Exception:
            raise JobError("job_store_unavailable") from None


class _LeaseLost(Exception):
    pass


class _Context(JobContext):
    def __init__(self, engine: PostgresJobEngine, record: JobRecord) -> None:
        self._engine = engine
        self._record = record
        self._handler_task: asyncio.Task | None = None
        self.job_id = record.job_id
        self.run_id = record.run_id
        self.attempt = record.attempt
        self.scope = record.scope
        self.cancelled = asyncio.Event()
        self.sandbox: SandboxHandle | None = None
        self.lease_lost = False

    async def heartbeat(self) -> None:
        try:
            requested = await self._engine.store.heartbeat(
                self.job_id,
                self.scope,
                self._engine.worker_id,
                self._engine._now(),
                self._engine.lease_s,
            )
        except JobError as exc:
            if exc.code == "job_lease_lost":
                self.lease_lost = True
                raise asyncio.CancelledError from None
            raise
        if requested:
            self.cancelled.set()
            if self._handler_task is not None:
                self._handler_task.cancel()
            raise asyncio.CancelledError


class PostgresJobEngine(JobEngine):
    """Execute durable jobs using fenced, short SQL store operations."""

    capabilities = frozenset({"owns_leases", "fake_clock", "engine_driven_schedules", "handler_timeout"})

    def __init__(
        self,
        store: SqlJobStore,
        registry: JobRegistry,
        guard: ScopeGuard,
        worker_id: str,
        lease_s: float = 30,
        poll_s: float = 0.1,
        clock: Callable[[], datetime] | None = None,
        *,
        concurrency: int = 4,
        sandbox: Sandbox | None = None,
    ) -> None:
        if not worker_id or lease_s <= 0 or poll_s <= 0 or concurrency < 1:
            raise ValueError("invalid worker configuration")
        self.store = store
        self.registry = registry
        self.guard = guard
        self.worker_id = worker_id
        self.lease_s = lease_s
        self.poll_s = poll_s
        self.clock = clock or (lambda: datetime.now(UTC))
        self.concurrency = concurrency

        self.sandbox = sandbox
        self._active: dict[str, tuple[asyncio.Task[None], _Context]] = {}
        self.scheduler = Scheduler(store, self.clock)

    def _now(self) -> datetime:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() != timedelta(0):
            raise JobError("job_store_invalid", retryable=False)
        return now

    async def enqueue(self, spec: JobSpec) -> JobRecord:
        self.registry.validate_payload(spec.job_type, spec.payload)
        digest = payload_hash(spec.payload)
        record = await self.store.insert_or_get(spec, now=self._now())
        persisted = await self.store.get_spec(record.job_id)
        if persisted is None or persisted.job_type != spec.job_type or payload_hash(persisted.payload) != digest:
            raise JobError("idempotency_conflict", retryable=False)
        return record

    async def get(self, job_id: str, scope: Scope) -> JobRecord:
        record = await self.store.get(job_id, scope)
        if record is None:
            raise JobError("job_not_found", retryable=False)
        return record

    async def cancel(self, job_id: str, scope: Scope) -> JobRecord:
        record = await self.store.request_cancel(job_id, scope, self._now())
        if record is None:
            raise JobError("job_not_found", retryable=False)
        active = self._active.get(job_id)
        if record.status is JobStatus.RUNNING and active is not None:
            _, context = active
            context.cancelled.set()
            if context._handler_task is not None:
                context._handler_task.cancel()
            await asyncio.gather(active[0], return_exceptions=True)
            return await self.get(job_id, scope)
        return record

    async def add_schedule(self, scope: Scope, *, job_type: str, cron: str, payload: dict) -> dict:
        try:
            next_fire_at = next_after(cron, self._now())
        except ValueError:
            raise JobError("cron_invalid", retryable=False) from None
        self.registry.validate_payload(job_type, payload)
        return await self.store.create_schedule(
            scope, job_type=job_type, cron=cron, payload=payload, next_fire_at=next_fire_at
        )

    async def disable_schedule(self, schedule_id: str, scope: Scope) -> None:
        if not await self.store.disable_schedule(scope, schedule_id):
            raise JobError("schedule_not_found", retryable=False)

    async def recover(self) -> int:
        now = self._now()
        # Lightweight store doubles used by offline engine tests predate sandbox recovery.
        if not hasattr(self.store, "expired_with_sandbox"):
            return len(await self.store.take_expired(now, self.concurrency * 4))
        expired = await self.store.expired_with_sandbox(now, self.concurrency * 4)
        transition_ids: list[tuple[str, int, str]] = []
        for record, ref in expired:
            spec = await self._load_spec(record)
            handler = self.registry.get(spec.job_type)
            has_sandbox = getattr(handler, "needs_sandbox", None) is not None
            sandbox_id = ref.get("sandbox_id")
            if not has_sandbox and not sandbox_id:
                transition_ids.append((record.job_id, record.attempt, record.run_id))
                continue
            if self.sandbox is None:
                await self.store.fail_recovery(record, now, "sandbox_not_configured")
                continue
            try:
                await self.sandbox.reap_run(f"{record.run_id}:{record.attempt}", record.scope)
                if sandbox_id:
                    await self.sandbox.reap_run(sandbox_id, record.scope)
            except Exception:
                await self.store.mark_reap_failed(record, now)
                continue
            transition_ids.append((record.job_id, record.attempt, record.run_id))
        recovered = await self.store.take_expired(now, self.concurrency * 4, transition_ids)
        return len(recovered)

    async def run_worker(self, stop: asyncio.Event) -> None:
        try:
            await self.recover()
            next_recovery = asyncio.get_running_loop().time() + self.lease_s
            while True:
                await self._collect_finished()
                if stop.is_set():
                    break
                loop_now = asyncio.get_running_loop().time()
                if loop_now >= next_recovery:
                    await self.recover()
                    next_recovery = loop_now + self.lease_s
                slots = self.concurrency - len(self._active)
                await self.scheduler.tick(self._now())
                if slots > 0:
                    claimed = await self.store.claim(self.worker_id, self._now(), self.lease_s, slots)
                    for record in claimed:
                        context = _Context(self, record)
                        task = asyncio.create_task(self._run_claimed(record, context))
                        self._active[record.job_id] = (task, context)
                if not self._active:
                    try:
                        await asyncio.wait_for(
                            stop.wait(), timeout=min(self.poll_s, max(0.001, next_recovery - loop_now))
                        )
                    except TimeoutError:
                        pass
                else:
                    done, _ = await asyncio.wait(
                        [task for task, _ in self._active.values()],
                        timeout=self.poll_s,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if done:
                        await self._collect_finished()
            outcomes = await asyncio.gather(*(task for task, _ in self._active.values()), return_exceptions=True)
            self._active.clear()
            for outcome in outcomes:
                if isinstance(outcome, BaseException) and not isinstance(outcome, asyncio.CancelledError):
                    raise outcome
        except BaseException:
            active = list(self._active.values())
            for task, _ in active:
                task.cancel()
            await asyncio.gather(*(task for task, _ in active), return_exceptions=True)
            self._active.clear()
            raise

    async def _collect_finished(self) -> None:
        finished = [(job_id, task) for job_id, (task, _) in self._active.items() if task.done()]
        for job_id, task in finished:
            del self._active[job_id]
            outcome = task.exception() if not task.cancelled() else None
            if outcome is not None:
                raise outcome

    async def _run_claimed(self, record: JobRecord, context: _Context) -> None:
        try:
            await self.guard.check(record.scope)
        except Exception as exc:
            if isinstance(exc, JobError) and exc.retryable:
                await self._finish_error(record, exc.code, True)
            else:
                code = exc.code if isinstance(exc, JobError) else "scope_denied"
                await self._finish(record, JobStatus.FAILED, code)
            return
        try:
            spec = await self._load_spec(record)
            self.registry.validate_payload(spec.job_type, spec.payload)
            handler = self.registry.get(spec.job_type)
            payload = handler.payload_model.model_validate(spec.payload)
        except JobError as exc:
            if exc.retryable:
                await self._finish_error(record, exc.code, True)
            else:
                await self._finish(record, JobStatus.FAILED, exc.code)
            return

        if context.cancelled.is_set():
            await self._finish(record, JobStatus.CANCELLED, None)
            return

        async def invoke_handler():
            sandbox_spec = getattr(handler, "needs_sandbox", None)
            if sandbox_spec is None:
                return await run_handler(handler, context, payload, timeout_s)
            if self.sandbox is None:
                raise JobError("sandbox_not_configured", retryable=False)
            async with sandbox_run(
                self.sandbox, f"{record.run_id}:{record.attempt}", record.scope, sandbox_spec
            ) as handle:
                context.sandbox = handle
                if not await self.store.record_sandbox(
                    record.job_id, record.scope, {"backend_id": handle.backend_id, "sandbox_id": handle.sandbox_id}
                ):
                    raise JobError("job_store_unavailable")
                return await run_handler(handler, context, payload, timeout_s)

        timeout_s = handler_timeout_s(handler)
        handler_task = asyncio.create_task(invoke_handler())
        context._handler_task = handler_task
        heartbeat_task = asyncio.create_task(self._heartbeat_loop(record, context, handler_task))
        try:
            try:
                await handler_task
            except asyncio.CancelledError:
                if context.lease_lost:
                    return
                await self._finish(record, JobStatus.CANCELLED, None)
            except JobError as exc:
                if context.cancelled.is_set():
                    await self._finish(record, JobStatus.CANCELLED, None)
                else:
                    await self._finish_error(record, exc.code, exc.retryable)
            except SandboxError:
                if context.cancelled.is_set():
                    await self._finish(record, JobStatus.CANCELLED, None)
                else:
                    await self._finish_error(record, "job_handler_error", True)
            except Exception:
                if context.cancelled.is_set():
                    await self._finish(record, JobStatus.CANCELLED, None)
                else:
                    await self._finish_error(record, "job_handler_error", True)
            else:
                status = JobStatus.CANCELLED if context.cancelled.is_set() else JobStatus.SUCCEEDED
                await self._finish(record, status, None)
        finally:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)

    async def _load_spec(self, record: JobRecord) -> JobSpec:
        spec = await self.store.get_spec(record.job_id)  # supplied by SQL store adapter
        if spec is None:
            raise JobError("job_store_invalid", retryable=False)
        return spec

    async def _heartbeat_loop(self, record: JobRecord, context: _Context, handler_task: asyncio.Task) -> None:
        lease_end = record.heartbeat_at or self._now() + timedelta(seconds=self.lease_s)
        while True:
            await asyncio.sleep(self.lease_s / 3)
            try:
                cancel_requested = await self.store.heartbeat(
                    record.job_id, record.scope, self.worker_id, self._now(), self.lease_s
                )
            except JobError as exc:
                if exc.code == "job_lease_lost":
                    context.lease_lost = True
                    handler_task.cancel()
                    raise _LeaseLost from None
                now = self._now()
                if lease_end is not None and now >= lease_end:
                    context.lease_lost = True
                    handler_task.cancel()
                    raise _LeaseLost from None
                _LOG.warning(
                    "job heartbeat failed",
                    extra={
                        "job_id": record.job_id,
                        "run_id": record.run_id,
                        "attempt": record.attempt,
                        "code": exc.code,
                    },
                )
                continue
            if cancel_requested:
                context.cancelled.set()
                handler_task.cancel()
                return
            lease_end = self._now() + timedelta(seconds=self.lease_s)

    async def _finish_error(self, record: JobRecord, code: str, retryable: bool) -> None:
        spec = await self._load_spec(record)
        if retryable and record.attempt < spec.retry.max_attempts:
            now = self._now()
            task = asyncio.create_task(
                self.store.schedule_retry(
                    record.job_id,
                    record.scope,
                    self.worker_id,
                    record.attempt,
                    now + timedelta(seconds=spec.retry.next_delay(record.attempt)),
                    now,
                    code=code,
                )
            )
            try:
                persisted = await asyncio.shield(task)
            except asyncio.CancelledError:
                await asyncio.wait({task})
                if not task.cancelled():
                    task.exception()
                raise
            if persisted:
                self._log(record, code)
        else:
            await self._finish(record, JobStatus.FAILED, code)

    async def _finish(self, record: JobRecord, status: JobStatus, code: str | None) -> None:
        task = asyncio.create_task(
            self.store.finish(
                record.job_id,
                record.scope,
                self.worker_id,
                record.attempt,
                self._now(),
                status=status,
                code=code,
            )
        )
        try:
            persisted = await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.wait({task})
            if not task.cancelled():
                task.exception()
            raise
        if persisted:
            self._log(record, code)

    @staticmethod
    def _log(record: JobRecord, code: str | None) -> None:
        _LOG.info(
            "job transition persisted",
            extra={"job_id": record.job_id, "run_id": record.run_id, "attempt": record.attempt, "code": code},
        )
