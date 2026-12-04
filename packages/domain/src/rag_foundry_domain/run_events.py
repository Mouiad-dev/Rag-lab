"""Run event log port: ordered, scoped events per run (ADR-0029). Payloads are opaque JSON text."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable

from rag_foundry_domain.documents import Scope

EVENT_MAX_BYTES = 256 * 1024
LIST_LIMIT_MAX = 500


def require_utc(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("datetime must be UTC-aware")


@dataclass(frozen=True)
class StoredRunEvent:
    scope: Scope
    run_id: str
    seq: int
    type: str
    at: datetime
    data_json: str


def validate_list_args(after_seq: int, limit: int) -> None:
    if type(after_seq) is not int or type(limit) is not int or after_seq < 0 or not 1 <= limit <= LIST_LIMIT_MAX:
        raise ValueError("invalid page")


@runtime_checkable
class RunEventRepository(Protocol):
    async def append(self, event: StoredRunEvent) -> None: ...

    async def list_after(self, scope: Scope, run_id: str, after_seq: int, limit: int = 100) -> list[StoredRunEvent]: ...

    async def last(self, scope: Scope, run_id: str) -> StoredRunEvent | None: ...
