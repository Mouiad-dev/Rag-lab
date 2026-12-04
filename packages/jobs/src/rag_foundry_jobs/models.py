"""Typed, immutable job definitions and records."""

import json
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from rag_foundry_domain.documents import Scope

MAX_PAYLOAD_BYTES = 64 * 1024
_Name = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")]
_Id = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"\S")]


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    RETRY_WAIT = "retry_wait"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RetryPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_attempts: int = Field(default=3, ge=1, le=10)
    backoff_s: float = Field(default=1.0, ge=0, allow_inf_nan=False)
    backoff_factor: float = Field(default=2.0, ge=1, allow_inf_nan=False)
    max_backoff_s: float = Field(default=60.0, ge=0, allow_inf_nan=False)

    def next_delay(self, attempt: int) -> float:
        """Return delay before the next attempt, where attempt is one-based."""
        if attempt < 1:
            raise ValueError("attempt must be at least one")
        return min(self.backoff_s * self.backoff_factor ** (attempt - 1), self.max_backoff_s)


def _json_safe_payload(value: dict) -> dict:
    try:
        encoded = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("payload must be JSON serializable") from exc
    if len(encoded.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValueError("payload exceeds 64 KiB")
    return value


class JobSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    job_type: _Name
    scope: Scope
    payload: dict
    idempotency_key: _Id
    run_at: datetime
    retry: RetryPolicy = Field(default_factory=RetryPolicy)

    @field_validator("payload")
    @classmethod
    def _payload_json_and_size(cls, value: dict) -> dict:
        return _json_safe_payload(value)

    @field_validator("run_at")
    @classmethod
    def _run_at_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("run_at must be timezone-aware UTC")
        return value


class JobRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: _Id
    run_id: _Id
    status: JobStatus
    attempt: int = Field(ge=0)
    scope: Scope
    last_error_code: str | None = Field(default=None, max_length=128)
    created_at: datetime
    updated_at: datetime
    run_at: datetime
    heartbeat_at: datetime | None = None
    engine_ref_ids: dict[str, str] = Field(default_factory=dict)


class JobListItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    record: JobRecord
    job_type: str
