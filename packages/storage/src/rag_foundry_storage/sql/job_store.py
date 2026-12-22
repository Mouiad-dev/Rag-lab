# ruff: noqa: E501
"""Short-transaction PostgreSQL job store (ADR-0015)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import StoreError
from rag_foundry_jobs.models import JobListItem, JobRecord, JobSpec, JobStatus, RetryPolicy
from rag_foundry_jobs.ports import JobError
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError, InterfaceError, OperationalError

from rag_foundry_storage.sql.database import Database

_JOB_COLUMNS = """job_id, run_id, tenant_id, project_id, job_type, payload_json, status, attempt, max_attempts,
    retry_json, idempotency_key, run_at, lease_owner, lease_expires_at, cancel_requested, last_error_code,
    engine_ref_json, sandbox_ref_json, created_at, updated_at"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _record(row: Any) -> JobRecord:
    try:
        engine = json.loads(row["engine_ref_json"] or "{}")
        return JobRecord(
            job_id=str(row["job_id"]),
            run_id=str(row["run_id"]),
            status=JobStatus(row["status"]),
            attempt=row["attempt"],
            scope=Scope(tenant_id=str(row["tenant_id"]), project_id=str(row["project_id"])),
            last_error_code=row["last_error_code"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            run_at=row["run_at"],
            heartbeat_at=row["lease_expires_at"],
            engine_ref_ids=engine,
        )
    except (ValidationError, ValueError, TypeError, json.JSONDecodeError):
        raise JobError("job_store_invalid", retryable=False) from None


def _scope_params(scope: Scope) -> dict[str, str]:
    return {"t": scope.tenant_id, "p": scope.project_id}


def _check_time(now: datetime) -> None:
    if now.tzinfo is None or now.utcoffset() != timedelta(0):
        raise JobError("job_store_invalid", retryable=False)


class SqlJobStore:
    """Persistent job records. Each public operation commits one short unit of work."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def _execute(self, work, *, write: bool = False):
        try:
            async with self._db.uow(read_only=not write) as uow:
                result = await work(uow.session)
                if write:
                    await uow.commit()
                return result
        except JobError:
            raise
        except (OperationalError, InterfaceError):
            raise JobError("job_store_unavailable") from None
        except StoreError:
            raise JobError("job_store_unavailable") from None
        except (DataError, IntegrityError):
            raise JobError("job_store_invalid", retryable=False) from None

    async def insert_or_get(self, spec: JobSpec, now: datetime | None = None) -> JobRecord:
        now = datetime.now(UTC) if now is None else now
        _check_time(now)
        payload_json = _json(spec.payload)
        retry_json = _json(spec.retry.model_dump(mode="json"))
        new_id, run_id = str(uuid.uuid4()), str(uuid.uuid4())

        async def work(session):
            inserted = await session.execute(
                text(f"""INSERT INTO jobs
                    (job_id, run_id, tenant_id, project_id, job_type, payload_json, status, attempt, max_attempts,
                     retry_json, idempotency_key, run_at, cancel_requested, created_at, updated_at)
                    VALUES (:id, :run, :t, :p, :type, :payload, 'queued', 0, :max_attempts, :retry, :key,
                            :run_at, false, :created, :created)
                    ON CONFLICT (tenant_id, project_id, idempotency_key) DO NOTHING RETURNING {_JOB_COLUMNS}"""),
                {
                    "id": new_id,
                    "run": run_id,
                    **_scope_params(spec.scope),
                    "type": spec.job_type,
                    "payload": payload_json,
                    "max_attempts": spec.retry.max_attempts,
                    "retry": retry_json,
                    "key": spec.idempotency_key,
                    "run_at": spec.run_at,
                    "created": now,
                },
            )
            row = inserted.mappings().first()
            if row is None:
                found = await session.execute(
                    text(
                        f"SELECT {_JOB_COLUMNS} FROM jobs WHERE tenant_id=:t AND project_id=:p AND idempotency_key=:key"
                    ),
                    {**_scope_params(spec.scope), "key": spec.idempotency_key},
                )
                row = found.mappings().first()
                if row is None:
                    raise JobError("job_store_invalid", retryable=False)
                if (
                    row["job_type"] != spec.job_type
                    or row["payload_json"] != payload_json
                    or row["retry_json"] != retry_json
                ):
                    raise JobError("idempotency_conflict", retryable=False)
                return _record(row)
            await self._event(session, row["job_id"], now, "queued", 0)
            return _record(row)

        return await self._execute(work, write=True)

    async def get(self, job_id: str, scope: Scope) -> JobRecord | None:
        async def work(session):
            result = await session.execute(
                text(f"SELECT {_JOB_COLUMNS} FROM jobs WHERE job_id=:id AND tenant_id=:t AND project_id=:p"),
                {"id": job_id, **_scope_params(scope)},
            )
            row = result.mappings().first()
            return None if row is None else _record(row)

        return await self._execute(work)

    async def list_jobs(
        self, scope: Scope, limit: int, before: datetime | None, before_id: str | None = None
    ) -> list[JobListItem]:
        if limit < 1:
            raise JobError("job_store_invalid", retryable=False)
        if before is not None:
            _check_time(before)
        if before_id is not None and before is None:
            raise JobError("job_store_invalid", retryable=False)
        columns = ", ".join(c.strip() for c in _JOB_COLUMNS.split(",") if c.strip() not in {"payload_json"})

        async def work(session):
            clause = ""
            if before is not None:
                clause = (
                    " AND created_at < :before"
                    if before_id is None
                    else " AND (created_at, job_id) < (:before, CAST(:before_id AS uuid))"
                )
            params: dict[str, Any] = {"lim": limit, **_scope_params(scope)}
            if before is not None:
                params["before"] = before
            if before_id is not None:
                params["before_id"] = before_id
            result = await session.execute(
                text(
                    f"SELECT {columns} FROM jobs WHERE tenant_id=:t AND project_id=:p{clause} "
                    "ORDER BY created_at DESC, job_id DESC LIMIT :lim"
                ),
                params,
            )
            return [JobListItem(record=_record(row), job_type=str(row["job_type"])) for row in result.mappings()]

        return await self._execute(work)

    async def list_recent(
        self, scope: Scope, job_types: tuple[str, ...], ended_since: datetime, limit: int
    ) -> list[JobListItem]:
        """Active jobs first, then jobs that ended at or after `ended_since`. Never returns payloads."""
        if limit < 1:
            raise JobError("job_store_invalid", retryable=False)
        _check_time(ended_since)
        columns = ", ".join(c.strip() for c in _JOB_COLUMNS.split(",") if c.strip() not in {"payload_json"})

        async def work(session):
            result = await session.execute(
                text(
                    f"SELECT {columns} FROM jobs WHERE tenant_id=:t AND project_id=:p "
                    "AND job_type = ANY(CAST(:types AS text[])) "
                    "AND (status IN ('queued','running','retry_wait') OR updated_at >= :since) "
                    "ORDER BY (status IN ('queued','running','retry_wait')) DESC, created_at DESC, job_id DESC LIMIT :lim"
                ),
                {**_scope_params(scope), "types": list(job_types), "since": ended_since, "lim": limit},
            )
            return [JobListItem(record=_record(row), job_type=str(row["job_type"])) for row in result.mappings()]

        return await self._execute(work)

    async def get_spec(self, job_id: str) -> JobSpec | None:
        """Load the immutable handler input and retry policy for an execution."""

        async def work(session):
            result = await session.execute(
                text("""SELECT tenant_id, project_id, job_type, payload_json, retry_json,
                    idempotency_key, run_at FROM jobs WHERE job_id=:id"""),
                {"id": job_id},
            )
            row = result.mappings().first()
            if row is None:
                return None
            try:
                return JobSpec(
                    job_type=row["job_type"],
                    scope=Scope(tenant_id=str(row["tenant_id"]), project_id=str(row["project_id"])),
                    payload=json.loads(row["payload_json"]),
                    retry=RetryPolicy.model_validate(json.loads(row["retry_json"])),
                    idempotency_key=row["idempotency_key"],
                    run_at=row["run_at"],
                )
            except (ValidationError, ValueError, TypeError, json.JSONDecodeError):
                raise JobError("job_store_invalid", retryable=False) from None

        return await self._execute(work)

    async def claim(self, worker_id: str, now: datetime, lease_s: float, limit: int) -> list[JobRecord]:
        _check_time(now)
        if not worker_id or lease_s <= 0 or limit < 1:
            raise JobError("job_store_invalid", retryable=False)
        lease_until = now + timedelta(seconds=lease_s)

        async def work(session):
            result = await session.execute(
                text(f"""SELECT {_JOB_COLUMNS} FROM jobs
                    WHERE status IN ('queued', 'retry_wait') AND last_error_code IS DISTINCT FROM 'reap_failed' AND run_at <= :now
                    ORDER BY run_at, created_at, job_id LIMIT :lim FOR UPDATE SKIP LOCKED"""),
                {"now": now, "lim": limit},
            )
            rows = result.mappings().all()
            records = []
            for row in rows:
                run_id = str(uuid.uuid4())
                updated = await session.execute(
                    text(f"""UPDATE jobs SET status='running', attempt=attempt+1, run_id=:run,
                        lease_owner=:worker, lease_expires_at=:expiry, updated_at=:now
                        WHERE job_id=:id AND tenant_id=:t AND project_id=:p RETURNING {_JOB_COLUMNS}"""),
                    {
                        "run": run_id,
                        "worker": worker_id,
                        "expiry": lease_until,
                        "now": now,
                        "id": row["job_id"],
                        "t": row["tenant_id"],
                        "p": row["project_id"],
                    },
                )
                claimed = updated.mappings().one()
                await self._event(session, claimed["job_id"], now, "claimed", claimed["attempt"])
                records.append(_record(claimed))
            return records

        return await self._execute(work, write=True)

    async def heartbeat(self, job_id: str, scope: Scope, worker_id: str, now: datetime, lease_s: float) -> bool:
        _check_time(now)
        if lease_s <= 0:
            raise JobError("job_store_invalid", retryable=False)

        async def work(session):
            result = await session.execute(
                text("""UPDATE jobs SET lease_expires_at=:expiry, updated_at=:now
                    WHERE job_id=:id AND tenant_id=:t AND project_id=:p AND lease_owner=:worker
                    AND status='running' AND lease_expires_at > :now
                    RETURNING cancel_requested, tenant_id, project_id, attempt"""),
                {
                    "expiry": now + timedelta(seconds=lease_s),
                    "now": now,
                    "id": job_id,
                    "worker": worker_id,
                    **_scope_params(scope),
                },
            )
            row = result.mappings().first()
            if row is None:
                raise JobError("job_lease_lost", retryable=True)
            await self._event(session, job_id, now, "heartbeat", row["attempt"])
            return bool(row["cancel_requested"])

        return await self._execute(work, write=True)

    async def finish(
        self,
        job_id: str,
        scope: Scope,
        worker_id: str,
        attempt: int,
        now: datetime,
        *,
        status: JobStatus,
        code: str | None = None,
    ) -> bool:
        _check_time(now)
        if status not in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED):
            raise JobError("job_store_invalid", retryable=False)

        async def work(session):
            result = await session.execute(
                text("""UPDATE jobs SET status=:status, last_error_code=:code, lease_owner=NULL,
                    lease_expires_at=NULL, updated_at=:now
                    WHERE job_id=:id AND tenant_id=:t AND project_id=:p AND lease_owner=:worker
                    AND attempt=:attempt AND status='running'
                    RETURNING tenant_id, project_id"""),
                {
                    "status": status.value,
                    "code": code,
                    "id": job_id,
                    "worker": worker_id,
                    "attempt": attempt,
                    "now": now,
                    **_scope_params(scope),
                },
            )
            row = result.mappings().first()
            if row is None:
                return False
            await self._event(session, job_id, now, "finished", attempt, code)
            return True

        return await self._execute(work, write=True)

    async def schedule_retry(
        self,
        job_id: str,
        scope: Scope,
        worker_id: str,
        attempt: int,
        at: datetime,
        now: datetime,
        *,
        code: str | None = None,
    ) -> bool:
        _check_time(at)
        _check_time(now)

        async def work(session):
            result = await session.execute(
                text("""UPDATE jobs SET status='retry_wait', run_at=:at, last_error_code=:code,
                    lease_owner=NULL, lease_expires_at=NULL, updated_at=:now
                    WHERE job_id=:id AND tenant_id=:t AND project_id=:p AND lease_owner=:worker
                    AND attempt=:attempt AND status='running'
                    RETURNING tenant_id, project_id"""),
                {
                    "at": at,
                    "now": now,
                    "code": code,
                    "id": job_id,
                    "worker": worker_id,
                    "attempt": attempt,
                    **_scope_params(scope),
                },
            )
            row = result.mappings().first()
            if row is None:
                return False
            await self._event(session, job_id, now, "retry", attempt, code)
            return True

        return await self._execute(work, write=True)

    async def request_cancel(self, job_id: str, scope: Scope, now: datetime) -> JobRecord | None:
        _check_time(now)

        async def work(session):
            result = await session.execute(
                text(f"""UPDATE jobs SET status=CASE WHEN status IN ('queued','retry_wait') THEN 'cancelled' ELSE status END,
                    cancel_requested=CASE WHEN status='running' THEN true ELSE cancel_requested END,
                    lease_owner=CASE WHEN status IN ('queued','retry_wait') THEN NULL ELSE lease_owner END,
                    lease_expires_at=CASE WHEN status IN ('queued','retry_wait') THEN NULL ELSE lease_expires_at END,
                    updated_at=:now WHERE job_id=:id AND tenant_id=:t AND project_id=:p
                    AND status IN ('queued','retry_wait','running') RETURNING {_JOB_COLUMNS}"""),
                {"id": job_id, "now": now, **_scope_params(scope)},
            )
            row = result.mappings().first()
            if row is None:
                return None
            if row["status"] == "cancelled":
                await self._event(session, job_id, row["updated_at"], "cancelled", row["attempt"])
            return _record(row)

        return await self._execute(work, write=True)

    async def take_expired(
        self, now: datetime, limit: int, ids: list[tuple[str, int, str]] | None = None
    ) -> list[JobRecord]:
        _check_time(now)
        if limit < 1:
            raise JobError("job_store_invalid", retryable=False)

        async def work(session):
            if ids is None:
                result = await session.execute(
                    text(f"""SELECT {_JOB_COLUMNS} FROM jobs WHERE status='running' AND lease_expires_at <= :now
                        ORDER BY lease_expires_at, job_id LIMIT :lim FOR UPDATE SKIP LOCKED"""),
                    {"now": now, "lim": limit},
                )
                rows = result.mappings().all()
            else:
                rows = []
                for job_id, attempt, run_id in ids[:limit]:
                    result = await session.execute(
                        text(f"""SELECT {_JOB_COLUMNS} FROM jobs WHERE job_id=:id AND status='running'
                            AND lease_expires_at <= :now AND attempt=:attempt AND run_id=:run
                            FOR UPDATE SKIP LOCKED"""),
                        {"id": job_id, "now": now, "attempt": attempt, "run": run_id},
                    )
                    row = result.mappings().first()
                    if row is not None:
                        rows.append(row)
            recovered = []
            for row in rows:
                status = "retry_wait" if row["attempt"] < row["max_attempts"] else "failed"
                result = await session.execute(
                    text(f"""UPDATE jobs SET status=:status, run_at=:now, last_error_code='job_lease_lost',
                        lease_owner=NULL, lease_expires_at=NULL, updated_at=:now
                        WHERE job_id=:id AND tenant_id=:t AND project_id=:p RETURNING {_JOB_COLUMNS}"""),
                    {"status": status, "now": now, "id": row["job_id"], "t": row["tenant_id"], "p": row["project_id"]},
                )
                recovered_row = result.mappings().one()
                await self._event(session, row["job_id"], now, "lease_expired", row["attempt"], "job_lease_lost")
                recovered.append(_record(recovered_row))
            return recovered

        return await self._execute(work, write=True)

    async def expired_with_sandbox(self, now: datetime, limit: int) -> list[tuple[JobRecord, dict[str, str]]]:
        _check_time(now)

        async def work(session):
            result = await session.execute(
                text(f"""SELECT {_JOB_COLUMNS} FROM jobs WHERE status='running' AND lease_expires_at <= :now
                    ORDER BY lease_expires_at, job_id LIMIT :lim"""),
                {"now": now, "lim": limit},
            )
            rows = result.mappings().all()
            output = []
            for row in rows:
                try:
                    ref = json.loads(row["sandbox_ref_json"] or "{}")
                except (TypeError, json.JSONDecodeError):
                    raise JobError("job_store_invalid", retryable=False) from None
                output.append((_record(row), ref))
            return output

        return await self._execute(work)

    async def mark_reap_failed(self, record: JobRecord, now: datetime) -> bool:
        _check_time(now)

        async def work(session):
            result = await session.execute(
                text("""UPDATE jobs SET status='retry_wait', last_error_code='reap_failed', run_at=:now,
                    lease_owner=NULL, lease_expires_at=NULL, updated_at=:now
                    WHERE job_id=:id AND tenant_id=:t AND project_id=:p AND status='running'
                    AND attempt=:attempt AND run_id=:run"""),
                {
                    "now": now,
                    "id": record.job_id,
                    "t": record.scope.tenant_id,
                    "p": record.scope.project_id,
                    "attempt": record.attempt,
                    "run": record.run_id,
                },
            )
            return result.rowcount == 1

        return await self._execute(work, write=True)

    async def fail_recovery(self, record: JobRecord, now: datetime, code: str) -> bool:
        _check_time(now)

        async def work(session):
            result = await session.execute(
                text("""UPDATE jobs SET status='failed', last_error_code=:code, lease_owner=NULL,
                    lease_expires_at=NULL, updated_at=:now
                    WHERE job_id=:id AND tenant_id=:t AND project_id=:p AND status='running'
                    AND attempt=:attempt AND run_id=:run"""),
                {
                    "code": code,
                    "now": now,
                    "id": record.job_id,
                    "t": record.scope.tenant_id,
                    "p": record.scope.project_id,
                    "attempt": record.attempt,
                    "run": record.run_id,
                },
            )
            return result.rowcount == 1

        return await self._execute(work, write=True)

    async def record_sandbox(self, job_id: str, scope: Scope, ref: dict[str, str]) -> bool:
        encoded = _json(ref)

        async def work(session):
            result = await session.execute(
                text(
                    "UPDATE jobs SET sandbox_ref_json=:ref, updated_at=now() WHERE job_id=:id AND tenant_id=:t AND project_id=:p"
                ),
                {"ref": encoded, "id": job_id, **_scope_params(scope)},
            )
            return result.rowcount == 1

        return await self._execute(work, write=True)

    async def list_schedules(self, scope: Scope) -> list[dict[str, Any]]:
        async def work(session):
            result = await session.execute(
                text("""SELECT schedule_id, tenant_id, project_id, job_type, cron, payload_json,
                    next_fire_at, enabled, last_fired_at FROM job_schedules WHERE tenant_id=:t AND project_id=:p
                    ORDER BY next_fire_at, schedule_id"""),
                _scope_params(scope),
            )
            return [dict(row) for row in result.mappings().all()]

        return await self._execute(work)

    async def create_schedule(
        self, scope: Scope, *, job_type: str, cron: str, payload: dict, next_fire_at: datetime
    ) -> dict[str, Any]:
        _check_time(next_fire_at)
        schedule_id = str(uuid.uuid4())

        async def work(session):
            result = await session.execute(
                text("""INSERT INTO job_schedules (schedule_id, tenant_id, project_id, job_type, cron, payload_json, next_fire_at)
                    VALUES (:id,:t,:p,:type,:cron,:payload,:next)
                    ON CONFLICT (tenant_id, project_id, job_type) DO UPDATE SET cron=EXCLUDED.cron,
                    payload_json=EXCLUDED.payload_json, next_fire_at=EXCLUDED.next_fire_at
                    RETURNING schedule_id, tenant_id, project_id, job_type, cron,
                    payload_json, next_fire_at, enabled, last_fired_at"""),
                {
                    "id": schedule_id,
                    **_scope_params(scope),
                    "type": job_type,
                    "cron": cron,
                    "payload": _json(payload),
                    "next": next_fire_at,
                },
            )
            return dict(result.mappings().one())

        return await self._execute(work, write=True)

    async def update_schedule(
        self,
        scope: Scope,
        schedule_id: str,
        *,
        job_type: str,
        cron: str,
        payload: dict,
        next_fire_at: datetime,
        enabled: bool,
    ) -> dict[str, Any] | None:
        _check_time(next_fire_at)

        async def work(session):
            result = await session.execute(
                text("""UPDATE job_schedules SET job_type=:type, cron=:cron, payload_json=:payload,
                    next_fire_at=:next, enabled=:enabled WHERE schedule_id=:id AND tenant_id=:t AND project_id=:p
                    RETURNING schedule_id, tenant_id, project_id, job_type, cron, payload_json, next_fire_at, enabled, last_fired_at"""),
                {
                    "id": schedule_id,
                    **_scope_params(scope),
                    "type": job_type,
                    "cron": cron,
                    "payload": _json(payload),
                    "next": next_fire_at,
                    "enabled": enabled,
                },
            )
            row = result.mappings().first()
            return None if row is None else dict(row)

        return await self._execute(work, write=True)

    async def delete_schedule(self, scope: Scope, schedule_id: str) -> bool:
        async def work(session):
            result = await session.execute(
                text("DELETE FROM job_schedules WHERE schedule_id=:id AND tenant_id=:t AND project_id=:p"),
                {"id": schedule_id, **_scope_params(scope)},
            )
            return result.rowcount == 1

        return await self._execute(work, write=True)

    async def disable_schedule(self, scope: Scope, schedule_id: str) -> bool:
        async def work(session):
            result = await session.execute(
                text("UPDATE job_schedules SET enabled=false WHERE schedule_id=:id AND tenant_id=:t AND project_id=:p"),
                {"id": schedule_id, **_scope_params(scope)},
            )
            return result.rowcount == 1

        return await self._execute(work, write=True)

    async def fire_due_schedules(self, now: datetime, next_after) -> int:
        """Atomically lock due schedules, insert jobs, and advance their cursors."""
        _check_time(now)

        async def work(session):
            selected = await session.execute(
                text("""SELECT schedule_id, tenant_id, project_id, job_type, cron, payload_json, next_fire_at
                    FROM job_schedules WHERE enabled=true AND next_fire_at <= :now
                    ORDER BY next_fire_at, schedule_id FOR UPDATE SKIP LOCKED"""),
                {"now": now},
            )
            rows = selected.mappings().all()
            for row in rows:
                fire_time = row["next_fire_at"]
                schedule_id = str(row["schedule_id"])
                key = f"sched:{schedule_id}:{fire_time.isoformat()}"
                job_id, run_id = str(uuid.uuid4()), str(uuid.uuid4())
                retry_json = _json(RetryPolicy().model_dump(mode="json"))
                inserted = await session.execute(
                    text("""INSERT INTO jobs
                        (job_id, run_id, tenant_id, project_id, job_type, payload_json, status, attempt,
                         max_attempts, retry_json, idempotency_key, run_at, cancel_requested, created_at, updated_at)
                        VALUES (:id, :run, :t, :p, :type, :payload, 'queued', 0, 3, :retry, :key, :fire, false, :now, :now)
                        ON CONFLICT (tenant_id, project_id, idempotency_key) DO NOTHING RETURNING job_id"""),
                    {
                        "id": job_id,
                        "run": run_id,
                        "t": row["tenant_id"],
                        "p": row["project_id"],
                        "type": row["job_type"],
                        "payload": row["payload_json"],
                        "retry": retry_json,
                        "key": key,
                        "fire": now,
                        "now": now,
                    },
                )
                inserted_id = inserted.scalar_one_or_none()
                if inserted_id is not None:
                    await self._event(session, inserted_id, now, "queued", 0)
                following = next_after(row["cron"], now)
                await session.execute(
                    text("""UPDATE job_schedules SET last_fired_at=:fire, next_fire_at=:next
                        WHERE schedule_id=:id"""),
                    {"fire": fire_time, "next": following, "id": row["schedule_id"]},
                )
            return len(rows)

        return await self._execute(work, write=True)

    @staticmethod
    async def _event(session, job_id, at, kind, attempt, code=None) -> None:
        await session.execute(
            text("""INSERT INTO job_events (job_id, seq, at, kind, attempt, code)
                SELECT :id, COALESCE(MAX(seq), 0)+1, :at, :kind, :attempt, :code
                FROM job_events WHERE job_id=:id"""),
            {"id": job_id, "at": at, "kind": kind, "attempt": attempt, "code": code},
        )
