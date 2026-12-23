"""API-facing queue operations for durable PostgreSQL jobs."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.models import JobListItem, JobRecord, JobSpec
from rag_foundry_jobs.ports import JobError
from rag_foundry_jobs.registry import payload_hash

from rag_foundry_storage.sql.job_store import SqlJobStore


class SqlJobQueue:
    def __init__(self, store: SqlJobStore, validate: Callable[[str, dict], None], clock=None) -> None:
        self.store = store
        self.validate = validate
        self.clock = clock or (lambda: datetime.now(UTC))

    def _now(self) -> datetime:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() != timedelta(0):
            raise JobError("job_store_invalid", retryable=False)
        return now

    async def enqueue(self, spec: JobSpec) -> JobRecord:
        self.validate(spec.job_type, spec.payload)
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

    async def list_recent(
        self, scope: Scope, *, job_types: tuple[str, ...], ended_since: datetime, limit: int
    ) -> list[JobListItem]:
        return await self.store.list_recent(scope, job_types, ended_since, limit)

    async def list(
        self, scope: Scope, *, limit: int, before: datetime | None, before_id: str | None = None
    ) -> list[JobListItem]:
        return await self.store.list_jobs(scope, limit, before, before_id)

    async def cancel(self, job_id: str, scope: Scope) -> JobRecord:
        record = await self.store.request_cancel(job_id, scope, self._now())
        if record is None:
            return await self.get(job_id, scope)
        return record
