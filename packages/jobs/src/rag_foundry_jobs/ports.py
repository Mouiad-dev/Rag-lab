"""Engine-neutral job ports and safe error codes."""

import asyncio
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox.ports import SandboxHandle, SandboxSpec

from rag_foundry_jobs.models import JobListItem, JobRecord, JobSpec


class JobError(Exception):
    """Job failure containing only a registered code, never exception text."""

    CODES = frozenset(
        {
            "job_type_unknown",
            "job_payload_invalid",
            "payload_secret_key",
            "job_not_found",
            "idempotency_conflict",
            "scope_denied",
            "job_handler_error",
            "job_timeout",
            "job_lease_lost",
            "job_error_code_invalid",
            "job_store_unavailable",
            "job_store_invalid",
            "job_scope_mismatch",
            "cron_invalid",
            "schedule_not_found",
            "sandbox_not_configured",
            "reap_failed",
            "engine_unavailable",
            "database_url_missing",
            "temporal_address_missing",
            "scout_config_invalid",
            "scout_profile_unknown",
            "scout_model_lacks_structured_output",
            "scout_providers_config_missing",
            "scout_failed_after_spend",
            "scout_store_failed",
            "scout_credential_unavailable",
            "scout_run_failed",
            "unsupported_extractor",
            "extraction_failed",
            "extraction_source_not_found",
            "geometry_view_mismatch",
            "page_render_limit",
            "unsupported_media",
            "page_set_source_not_found",
            "page_set_failed",
            "index_source_not_found",
            "non_local_model",
            "provider_unavailable",
            "index_build_failed",
            "test_set_not_found",
            "test_set_changed",
            "test_set_incomplete",
            "technique_unavailable",
            "binding_failed",
            "experiment_failed",
        }
    )

    def __init__(self, code: str, *, retryable: bool = True) -> None:
        if code not in self.CODES:
            code = "job_error_code_invalid"
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class JobContext(Protocol):
    job_id: str
    run_id: str
    attempt: int
    scope: Scope
    cancelled: asyncio.Event
    sandbox: SandboxHandle | None

    async def heartbeat(self) -> None: ...


@runtime_checkable
class JobHandler(Protocol):
    # Optional: a handler may also declare `timeout_s: float | None` (seconds, finite, > 0).
    # It is deliberately not a Protocol member so handlers without it still match.
    payload_model: type[BaseModel]
    needs_sandbox: SandboxSpec | None

    async def run(self, ctx: JobContext, payload: Any) -> None: ...


@runtime_checkable
class JobEngine(Protocol):
    capabilities: frozenset[str]

    async def enqueue(self, spec: JobSpec) -> JobRecord: ...

    async def get(self, job_id: str, scope: Scope) -> JobRecord: ...

    async def cancel(self, job_id: str, scope: Scope) -> JobRecord: ...

    async def add_schedule(self, scope: Scope, *, job_type: str, cron: str, payload: dict) -> dict: ...

    async def disable_schedule(self, schedule_id: str, scope: Scope) -> None: ...

    async def run_worker(self, stop: asyncio.Event) -> None: ...

    async def recover(self) -> int: ...


@runtime_checkable
class JobQueue(Protocol):
    async def enqueue(self, spec: JobSpec) -> JobRecord: ...

    async def get(self, job_id: str, scope: Scope) -> JobRecord: ...

    async def list_recent(
        self, scope: Scope, *, job_types: tuple[str, ...], ended_since: datetime, limit: int
    ) -> list[JobListItem]:
        """Jobs of these types that are active or ended at or after `ended_since`.

        Active jobs come first, then newest first, so `limit` drops ended jobs before active ones.
        """
        ...

    async def list(
        self, scope: Scope, *, limit: int, before: datetime | None, before_id: str | None = None
    ) -> list[JobListItem]: ...

    async def cancel(self, job_id: str, scope: Scope) -> JobRecord: ...


class ScopeGuard(Protocol):
    async def check(self, scope: Scope) -> None: ...
