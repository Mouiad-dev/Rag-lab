"""Test-only, non-durable in-memory JobEngine reference implementation."""

import asyncio
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.models import JobListItem, JobRecord, JobSpec, JobStatus
from rag_foundry_jobs.ports import JobError, ScopeGuard
from rag_foundry_jobs.registry import JobRegistry, handler_timeout_s, payload_hash, run_handler
from rag_foundry_sandbox import sandbox_run
from rag_foundry_sandbox.errors import SandboxError
from rag_foundry_sandbox.ports import Sandbox, SandboxHandle

from rag_foundry_worker.jobs.cron import next_after


class InMemoryJobStore:
    """Mutable store object that can be shared across reference-engine restarts."""

    def __init__(self) -> None:
        self.records: dict[str, JobRecord] = {}
        self.specs: dict[str, JobSpec] = {}
        self.idempotency: dict[tuple[str, str], tuple[str, str, str]] = {}
        self.schedules: dict[str, dict] = {}
        self.sandbox_refs: dict[str, dict[str, str]] = {}
        self.lock = asyncio.Lock()

    async def record_sandbox(self, job_id: str, scope: Scope, ref: dict[str, str]) -> bool:
        async with self.lock:
            record = self.records.get(job_id)
            if record is None or record.scope != scope:
                return False
            self.sandbox_refs[job_id] = dict(ref)
            return True

    async def create_schedule(self, scope: Scope, *, job_type: str, cron: str, payload: dict, next_fire_at: datetime):
        async with self.lock:
            for existing in self.schedules.values():
                if existing["scope"] == scope and existing["job_type"] == job_type:
                    existing.update(cron=cron, payload=payload, next_fire_at=next_fire_at)
                    return dict(existing)
            schedule = {
                "schedule_id": str(uuid.uuid4()),
                "scope": scope,
                "job_type": job_type,
                "cron": cron,
                "payload": payload,
                "next_fire_at": next_fire_at,
                "enabled": True,
                "last_fired_at": None,
            }
            self.schedules[schedule["schedule_id"]] = schedule
            return dict(schedule)

    async def disable_schedule(self, scope: Scope, schedule_id: str) -> bool:
        async with self.lock:
            schedule = self.schedules.get(schedule_id)
            if schedule is None or schedule["scope"] != scope:
                return False
            schedule["enabled"] = False
            return True

    async def fire_due_schedules(self, now: datetime, next_after_func=next_after) -> int:
        async with self.lock:
            due = sorted(
                (item for item in self.schedules.values() if item["enabled"] and item["next_fire_at"] <= now),
                key=lambda item: (item["next_fire_at"], item["schedule_id"]),
            )
            for schedule in due:
                fire_time = schedule["next_fire_at"]
                key = f"sched:{schedule['schedule_id']}:{fire_time.isoformat()}"
                spec = JobSpec(
                    job_type=schedule["job_type"],
                    scope=schedule["scope"],
                    payload=schedule["payload"],
                    idempotency_key=key,
                    run_at=now,
                )
                scope_id = _scope_key(spec.scope)
                idem = (scope_id, key)
                existing = self.idempotency.get(idem)
                if existing is None:
                    record = JobRecord(
                        job_id=str(uuid.uuid4()),
                        run_id=str(uuid.uuid4()),
                        status=JobStatus.QUEUED,
                        attempt=0,
                        scope=spec.scope,
                        created_at=now,
                        updated_at=now,
                        run_at=now,
                    )
                    self.records[record.job_id] = record
                    self.specs[record.job_id] = spec
                    self.idempotency[idem] = (record.job_id, spec.job_type, payload_hash(spec.payload))
                schedule["last_fired_at"] = fire_time
                schedule["next_fire_at"] = next_after_func(schedule["cron"], now)
            return len(due)


class _Context:
    def __init__(self, engine: "InMemoryJobEngine", record: JobRecord) -> None:
        self._engine = engine
        self.job_id = record.job_id
        self.run_id = record.run_id
        self.attempt = record.attempt
        self.scope = record.scope
        self.cancelled = asyncio.Event()
        self.sandbox: SandboxHandle | None = None

    async def heartbeat(self) -> None:
        async with self._engine.store.lock:
            record = self._engine.store.records.get(self.job_id)
            if record is not None and record.status is JobStatus.RUNNING:
                now = self._engine._now()
                self._engine.store.records[self.job_id] = record.model_copy(
                    update={"heartbeat_at": now, "updated_at": now}
                )


def _before(record, before, before_id) -> bool:
    if before is None:
        return True
    if before_id is None:
        return record.created_at < before
    return (record.created_at, record.job_id) < (before, before_id)


class InMemoryJobEngine:
    """Test-only, non-durable engine implementing the shared job contract."""

    capabilities = frozenset({"owns_leases", "fake_clock", "engine_driven_schedules", "handler_timeout"})

    def __init__(
        self,
        registry: JobRegistry,
        guard: ScopeGuard,
        clock: Callable[[], datetime],
        store: InMemoryJobStore | None = None,
        lease_timeout_s: float = 30.0,
        sandbox: Sandbox | None = None,
    ) -> None:
        self.registry = registry
        self.guard = guard
        self.clock = clock
        self.store = store or InMemoryJobStore()
        if lease_timeout_s < 0:
            raise ValueError("lease_timeout_s must be nonnegative")
        self.lease_timeout_s = lease_timeout_s

        self.sandbox = sandbox
        self._active: dict[str, tuple[asyncio.Task[None], _Context]] = {}
        from rag_foundry_worker.jobs.scheduler import Scheduler

        self.scheduler = Scheduler(self.store, clock)

    def _now(self) -> datetime:
        current = self.clock()
        if current.tzinfo is None or current.utcoffset() != timedelta(0):
            raise ValueError("clock must return timezone-aware UTC")
        return current

    async def enqueue(self, spec: JobSpec) -> JobRecord:
        self.registry.validate_payload(spec.job_type, spec.payload)
        digest = payload_hash(spec.payload)
        scope_id = _scope_key(spec.scope)
        idem = (scope_id, spec.idempotency_key)
        async with self.store.lock:
            old = self.store.idempotency.get(idem)
            if old is not None:
                old_job_id, old_type, old_digest = old
                if old_type != spec.job_type or old_digest != digest:
                    raise JobError("idempotency_conflict", retryable=False)
                return self.store.records[old_job_id]
            now = self._now()
            record = JobRecord(
                job_id=str(uuid.uuid4()),
                run_id=str(uuid.uuid4()),
                status=JobStatus.QUEUED,
                attempt=0,
                scope=spec.scope,
                created_at=now,
                updated_at=now,
                run_at=spec.run_at,
            )
            self.store.records[record.job_id] = record
            self.store.specs[record.job_id] = spec
            self.store.idempotency[idem] = (record.job_id, spec.job_type, digest)
            return record

    async def add_schedule(self, scope: Scope, *, job_type: str, cron: str, payload: dict) -> dict:
        try:
            following = next_after(cron, self._now())
        except ValueError:
            raise JobError("cron_invalid", retryable=False) from None
        self.registry.validate_payload(job_type, payload)
        return await self.store.create_schedule(
            scope, job_type=job_type, cron=cron, payload=payload, next_fire_at=following
        )

    async def disable_schedule(self, schedule_id: str, scope: Scope) -> None:
        if not await self.store.disable_schedule(scope, schedule_id):
            raise JobError("schedule_not_found", retryable=False)

    async def get(self, job_id: str, scope: Scope) -> JobRecord:
        async with self.store.lock:
            record = self.store.records.get(job_id)
            if record is None or record.scope != scope:
                raise JobError("job_not_found", retryable=False)
            return record

    async def list_recent(
        self, scope: Scope, *, job_types: tuple[str, ...], ended_since: datetime, limit: int
    ) -> list[JobListItem]:
        ended = (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED)
        async with self.store.lock:
            rows = [
                r
                for r in self.store.records.values()
                if r.scope == scope
                and self.store.specs[r.job_id].job_type in job_types
                and (r.status not in ended or r.updated_at >= ended_since)
            ]
            rows.sort(key=lambda r: (r.status not in ended, r.created_at, r.job_id), reverse=True)
            return [JobListItem(record=r, job_type=self.store.specs[r.job_id].job_type) for r in rows[:limit]]

    async def list(
        self, scope: Scope, *, limit: int, before: datetime | None, before_id: str | None = None
    ) -> list[JobListItem]:
        async with self.store.lock:
            rows = [r for r in self.store.records.values() if r.scope == scope and _before(r, before, before_id)]
            rows.sort(key=lambda r: (r.created_at, r.job_id), reverse=True)
            return [JobListItem(record=r, job_type=self.store.specs[r.job_id].job_type) for r in rows[:limit]]

    async def cancel(self, job_id: str, scope: Scope) -> JobRecord:
        async with self.store.lock:
            record = self.store.records.get(job_id)
            if record is None or record.scope != scope:
                raise JobError("job_not_found", retryable=False)
            if record.status in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED):
                return record
            active = self._active.get(job_id)
            if active is None:
                updated = record.model_copy(update={"status": JobStatus.CANCELLED, "updated_at": self._now()})
                self.store.records[job_id] = updated
                return updated
            task, context = active
            context.cancelled.set()
            self.store.records[job_id] = record.model_copy(
                update={"status": JobStatus.CANCELLED, "updated_at": self._now(), "heartbeat_at": None}
            )
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return await self.get(job_id, scope)

    async def recover(self) -> int:
        """Make records left running by a lost worker eligible for at-least-once retry."""
        async with self.store.lock:
            now = self._now()
            cutoff = now - timedelta(seconds=self.lease_timeout_s)
            abandoned = [
                r
                for r in self.store.records.values()
                if r.status is JobStatus.RUNNING and r.heartbeat_at is not None and r.heartbeat_at < cutoff
            ]
            for record in abandoned:
                handler = self.registry.get(self.store.specs[record.job_id].job_type)
                ref = self.store.sandbox_refs.get(record.job_id)
                has_sandbox = getattr(handler, "needs_sandbox", None) is not None
                if has_sandbox or (ref and ref.get("sandbox_id")):
                    if self.sandbox is None:
                        self.store.records[record.job_id] = record.model_copy(
                            update={
                                "status": JobStatus.FAILED,
                                "last_error_code": "sandbox_not_configured",
                                "updated_at": now,
                                "heartbeat_at": None,
                            }
                        )
                        continue
                    try:
                        await self.sandbox.reap_run(f"{record.run_id}:{record.attempt}", record.scope)
                        if ref and ref.get("sandbox_id"):
                            await self.sandbox.reap_run(ref["sandbox_id"], record.scope)
                    except Exception:
                        self.store.records[record.job_id] = record.model_copy(
                            update={
                                "status": JobStatus.RETRY_WAIT,
                                "last_error_code": "reap_failed",
                                "run_at": now,
                                "updated_at": now,
                                "heartbeat_at": None,
                            }
                        )
                        continue
                if record.attempt >= self.store.specs[record.job_id].retry.max_attempts:
                    self.store.records[record.job_id] = record.model_copy(
                        update={
                            "status": JobStatus.FAILED,
                            "last_error_code": "job_lease_lost",
                            "updated_at": now,
                            "heartbeat_at": None,
                        }
                    )
                else:
                    self.store.records[record.job_id] = record.model_copy(
                        update={"status": JobStatus.QUEUED, "updated_at": now, "heartbeat_at": None}
                    )
            return len(abandoned)

    async def run_worker(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.scheduler.tick(self._now())
            record = await self._claim_one()
            if record is None:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=0.05)
                except TimeoutError:
                    pass
                continue
            if record.status is not JobStatus.RUNNING:
                continue
            context = _Context(self, record)
            task = asyncio.create_task(self._execute(record, context))
            self._active[record.job_id] = (task, context)
            try:
                outcomes = await asyncio.gather(task, return_exceptions=True)
                outcome = outcomes[0]
                if isinstance(outcome, BaseException) and not isinstance(outcome, asyncio.CancelledError):
                    raise outcome
            finally:
                self._active.pop(record.job_id, None)

    async def _claim_one(self) -> JobRecord | None:
        async with self.store.lock:
            now = self._now()
            candidates = sorted(
                (
                    record
                    for record in self.store.records.values()
                    if record.status in (JobStatus.QUEUED, JobStatus.RETRY_WAIT)
                    and record.last_error_code != "reap_failed"
                    and record.run_at <= now
                ),
                key=lambda record: (record.run_at, record.created_at, record.job_id),
            )
            if not candidates:
                return None
            record = candidates[0]
            spec = self.store.specs[record.job_id]
            try:
                await self.guard.check(record.scope)
            except Exception:
                updated = record.model_copy(
                    update={
                        "status": JobStatus.FAILED,
                        "last_error_code": "scope_denied",
                        "updated_at": now,
                    }
                )
                self.store.records[record.job_id] = updated
                return updated
            try:
                self.registry.validate_payload(spec.job_type, spec.payload)
            except JobError as exc:
                updated = record.model_copy(
                    update={"status": JobStatus.FAILED, "last_error_code": exc.code, "updated_at": now}
                )
                self.store.records[record.job_id] = updated
                return updated
            claimed = record.model_copy(
                update={
                    "status": JobStatus.RUNNING,
                    "run_id": str(uuid.uuid4()),
                    "attempt": record.attempt + 1,
                    "updated_at": now,
                    "heartbeat_at": now,
                }
            )
            self.store.records[record.job_id] = claimed
            return claimed

    async def _execute(self, record: JobRecord, context: _Context) -> None:
        spec = self.store.specs[record.job_id]
        handler = self.registry.get(spec.job_type)
        payload = handler.payload_model.model_validate(spec.payload)
        timeout_s = handler_timeout_s(handler)
        try:
            sandbox_spec = getattr(handler, "needs_sandbox", None)
            if sandbox_spec is None:
                await run_handler(handler, context, payload, timeout_s)
            else:
                if self.sandbox is None:
                    raise JobError("sandbox_not_configured", retryable=False)
                async with sandbox_run(
                    self.sandbox, f"{record.run_id}:{record.attempt}", record.scope, sandbox_spec
                ) as handle:
                    context.sandbox = handle
                    recorded = await self.store.record_sandbox(
                        record.job_id,
                        record.scope,
                        {"backend_id": handle.backend_id, "sandbox_id": handle.sandbox_id},
                    )
                    if not recorded:
                        raise JobError("job_store_unavailable")
                    await run_handler(handler, context, payload, timeout_s)
        except SandboxError:
            await self._finish_error(record, "job_handler_error", True)
        except asyncio.CancelledError:
            await _shielded_update(self, record, JobStatus.CANCELLED, None, None)
            raise
        except JobError as exc:
            await self._finish_error(record, exc.code, exc.retryable)
        except Exception:
            await self._finish_error(record, "job_handler_error", True)
        else:
            await _shielded_update(self, record, JobStatus.SUCCEEDED, None, None)

    async def _finish_error(self, record: JobRecord, code: str, retryable: bool) -> None:
        spec = self.store.specs[record.job_id]
        if retryable and record.attempt < spec.retry.max_attempts:
            delay = spec.retry.next_delay(record.attempt)
            status = JobStatus.RETRY_WAIT
            run_at = self._now() + timedelta(seconds=delay)
        else:
            status = JobStatus.FAILED
            run_at = None
        await _shielded_update(self, record, status, code, run_at)


async def _shielded_update(
    engine: InMemoryJobEngine, record: JobRecord, status: JobStatus, code: str | None, run_at: datetime | None
) -> None:
    task = asyncio.create_task(_persist_update(engine, record, status, code, run_at))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.wait({task})
        if not task.cancelled():
            task.exception()
        raise


async def _persist_update(
    engine: InMemoryJobEngine, expected: JobRecord, status: JobStatus, code: str | None, run_at: datetime | None
) -> None:
    async with engine.store.lock:
        record = engine.store.records.get(expected.job_id)
        if (
            record is None
            or record.status is not JobStatus.RUNNING
            or record.attempt != expected.attempt
            or record.run_id != expected.run_id
        ):
            return
        updates = {"status": status, "last_error_code": code, "updated_at": engine._now(), "heartbeat_at": None}
        if run_at is not None:
            updates["run_at"] = run_at
        engine.store.records[expected.job_id] = record.model_copy(update=updates)


def _scope_key(scope: Scope) -> str:
    return scope.tenant_id + ":" + scope.project_id
