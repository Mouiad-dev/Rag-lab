"""Secret-free workflow state, limits and scoped thread ids.

The state holds IDs, hashes, counters and small JSON notes only. It never holds clients, model profiles, URLs or
environment values, and never passes through pickle: it is plain JSON (`to_json` / `from_json`, Decimal as a string).
"""

import hashlib
import json
import re
import unicodedata
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator
from rag_foundry_domain.documents import Scope, Sha256Hex
from rag_foundry_domain.errors import WorkflowError

_FROZEN = ConfigDict(frozen=True, extra="forbid")

_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_SECRET_PARTS = frozenset(
    {
        "key",
        "apikey",
        "token",
        "secret",
        "password",
        "passwd",
        "auth",
        "authorization",
        "cookie",
        "credential",
        "credentials",
        "bearer",
    }
)
_SPLIT_RE = re.compile(r"[_.\-]")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_MAX_STR = 4000
_MAX_NOTES = 32
_MAX_OUTPUT_BYTES = 64 * 1024
_MAX_DEPTH = 16
_MAX_EVIDENCE = 200


def canonical_uuid(value: str) -> str:
    """Return `value` if it is a canonical lowercase UUID string, else raise WorkflowError (invalid_run_id)."""
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise WorkflowError("invalid_run_id")
    except (ValueError, AttributeError, TypeError) as exc:
        raise WorkflowError("invalid_run_id") from exc
    return value


CanonicalUuid = Annotated[str, AfterValidator(canonical_uuid)]


def query_hash(text: str) -> str:
    """SHA-256 hex of the NFC-normalised, casefolded text."""
    return hashlib.sha256(unicodedata.normalize("NFC", text).casefold().encode("utf-8")).hexdigest()


def thread_id(scope: Scope, run_id: str) -> str:
    """Thread id built from scope and run id (canonical UUIDs only)."""
    return f"{canonical_uuid(scope.tenant_id)}:{canonical_uuid(scope.project_id)}:{canonical_uuid(run_id)}"


def _check_keys(value: Any, depth: int = 0) -> None:
    if depth > _MAX_DEPTH:
        raise ValueError("data is nested too deeply")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not _KEY_RE.match(key):
                raise ValueError("invalid key")
            if any(part in _SECRET_PARTS for part in _SPLIT_RE.split(_CAMEL_RE.sub("_", key).lower())):
                raise ValueError("key looks like a secret")
            _check_keys(item, depth + 1)
    elif isinstance(value, list | tuple):
        for item in value:
            _check_keys(item, depth + 1)


def _finite(value: float) -> bool:
    return value == value and value not in (float("inf"), float("-inf"))


def _check_json(value: Any, depth: int = 0) -> None:
    if depth > _MAX_DEPTH:
        raise ValueError("data is nested too deeply")
    if value is None or isinstance(value, bool | int | str):
        return
    if isinstance(value, float):
        if not _finite(value):
            raise ValueError("non-finite number")
        return
    if isinstance(value, list):
        for item in value:
            _check_json(item, depth + 1)
        return
    if isinstance(value, dict):
        for item in value.values():
            _check_json(item, depth + 1)
        return
    raise ValueError("value is not plain JSON")


class EvidenceRef(BaseModel):
    """A pointer to retrieved evidence. No passage text."""

    model_config = _FROZEN
    chunk_id: str = Field(min_length=1, max_length=128)
    extraction_view_id: str = Field(min_length=1, max_length=128)
    start: int = Field(ge=0)
    end: int
    text_sha256: Sha256Hex

    @field_validator("end")
    @classmethod
    def _end_after_start(cls, value: int, info: Any) -> int:
        start = info.data.get("start")
        if start is not None and value <= start:
            raise ValueError("end must be greater than start")
        return value


class WorkflowLimits(BaseModel):
    model_config = _FROZEN
    max_steps: int = Field(default=12, ge=1, le=50)
    max_rounds: int = Field(default=2, ge=0, le=5)
    max_wall_s: int = Field(default=120, ge=1, le=900)
    max_model_calls: int = Field(default=30, ge=1, le=200)
    max_usd: Decimal = Field(default=Decimal(0), ge=0)
    max_output_tokens: int = Field(default=512, ge=16, le=4096)


Status = Literal["running", "completed", "budget_exhausted", "no_progress", "cancelled"]


class WorkflowState(BaseModel):
    """Checkpointed workflow state: IDs and hashes only, plain JSON, no secrets.

    It never holds clients, model profiles, URLs or environment values.
    """

    model_config = _FROZEN

    schema_version: Literal[1] = 1
    run_id: CanonicalUuid
    workflow_id: str = Field(pattern=r"^[CR]\d{2}$")
    workflow_version: str = Field(pattern=r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")
    tenant_id: CanonicalUuid
    project_id: CanonicalUuid
    question: str = Field(min_length=1, max_length=2000)

    node: str | None = None
    step: int = Field(default=0, ge=0)
    round: int = Field(default=0, ge=0)
    visited_queries: tuple[Sha256Hex, ...] = ()
    evidence: tuple[EvidenceRef, ...] = Field(default=(), max_length=_MAX_EVIDENCE)

    status: Status = "running"
    exit_reason: str | None = Field(default=None, max_length=64)

    spent_usd: Decimal = Field(default=Decimal(0), ge=0)
    model_calls: int = Field(default=0, ge=0)
    elapsed_s: float = Field(default=0.0, ge=0, allow_inf_nan=False)

    notes: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] | None = None

    @field_validator("notes")
    @classmethod
    def _check_notes(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > _MAX_NOTES:
            raise ValueError("too many notes")
        _check_keys(value)
        for item in value.values():
            if item is None or isinstance(item, bool | int):
                continue
            if isinstance(item, float):
                if not _finite(item):
                    raise ValueError("non-finite number")
                continue
            if isinstance(item, str):
                if len(item) > _MAX_STR:
                    raise ValueError("note is too long")
                continue
            if isinstance(item, list) and all(isinstance(x, str) and len(x) <= _MAX_STR for x in item):
                continue
            raise ValueError("note must be a JSON scalar or a list of strings")
        return value

    @field_validator("output")
    @classmethod
    def _check_output(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return value
        _check_keys(value)
        _check_json(value)
        if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")) > _MAX_OUTPUT_BYTES:
            raise ValueError("output is too large")
        return value

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "WorkflowState":
        return cls.model_validate(data)
