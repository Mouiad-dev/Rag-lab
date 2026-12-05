"""Stored experiment run records: scoped, immutable, content-addressed by results hash.

`results_json` is opaque here (an evaluation run-results document); the domain does not parse it
and stores no metrics, question text or document text beside it.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from rag_foundry_domain.documents import Scope, Sha256Hex, UtcDatetime, Uuid4
from rag_foundry_domain.errors import ExperimentError

RESULTS_MAX_BYTES = 4_194_304
LIST_LIMIT_MAX = 100

_FROZEN = ConfigDict(frozen=True, extra="forbid")

Split = Literal["dev", "validation", "held_out"]
RunId = Annotated[str, Field(pattern=r"^run-[0-9a-f]{16}$")]


def results_sha256_of(results_json: str) -> str:
    return hashlib.sha256(results_json.encode("utf-8")).hexdigest()


def parse_experiment_id(value: object) -> str | None:
    """Canonical lowercase UUID or None; callers map None to NotFoundError."""
    if not isinstance(value, str):
        return None
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    return value if str(parsed) == value else None


class ExperimentTechnique(BaseModel):
    model_config = _FROZEN
    label: str = Field(min_length=1, max_length=128)
    technique_id: str = Field(min_length=1, max_length=128)


def _unique(values: tuple[object, ...]) -> tuple[object, ...]:
    if len(set(values)) != len(values):
        raise ValueError("duplicate entries")
    return values


class _RunFields(BaseModel):
    model_config = _FROZEN
    run_id: RunId
    dataset_id: str = Field(min_length=1, max_length=128)
    dataset_version: str = Field(min_length=1, max_length=64)
    code_version: str = Field(min_length=1, max_length=80)
    techniques: Annotated[tuple[ExperimentTechnique, ...], Field(min_length=1, max_length=20)]
    splits: Annotated[tuple[Split, ...], Field(min_length=1, max_length=3), AfterValidator(_unique)]
    recorded_by: str = Field(min_length=1, max_length=128)


def _check_results(value: str) -> str:
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError("results must be valid UTF-8") from None
    if size > RESULTS_MAX_BYTES:
        raise ExperimentError("experiment_results_too_large")
    return value


class NewExperimentRun(_RunFields):
    results_json: Annotated[str, Field(min_length=1)]

    @field_validator("results_json")
    @classmethod
    def _size(cls, value: str) -> str:
        return _check_results(value)

    @property
    def results_sha256(self) -> str:
        return results_sha256_of(self.results_json)


class ExperimentRunSummary(_RunFields):
    id: Uuid4
    scope: Scope
    results_sha256: Sha256Hex
    recorded_at: UtcDatetime


class ExperimentRun(ExperimentRunSummary):
    results_json: Annotated[str, Field(min_length=1)]

    @field_validator("results_json")
    @classmethod
    def _size(cls, value: str) -> str:
        return _check_results(value)

    @model_validator(mode="after")
    def _hash_matches(self) -> ExperimentRun:
        if self.results_sha256 != results_sha256_of(self.results_json):
            raise ValueError("results hash mismatch")
        return self

    def summary(self) -> ExperimentRunSummary:
        return ExperimentRunSummary(**self.model_dump(exclude={"results_json"}))


def validate_list_args(limit: int, before: tuple[datetime, str] | None) -> None:
    if type(limit) is not int or not 1 <= limit <= LIST_LIMIT_MAX:
        raise ValueError("invalid limit")
    if before is not None:
        stamp, row_id = before
        if not isinstance(stamp, datetime) or stamp.utcoffset() is None or parse_experiment_id(row_id) is None:
            raise ValueError("invalid cursor")


@runtime_checkable
class ExperimentRunRepository(Protocol):
    async def record(self, scope: Scope, new: NewExperimentRun, now: datetime) -> ExperimentRun: ...

    async def list_runs(
        self, scope: Scope, *, limit: int = 50, before: tuple[datetime, str] | None = None
    ) -> tuple[ExperimentRunSummary, ...]: ...

    async def get(self, scope: Scope, id: str) -> ExperimentRun: ...
