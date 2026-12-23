"""Run event contract, version 1: the streamed lifecycle of one assistant run.

Additive to the run contract. ``answer_delta`` text is unchecked draft text; ``run_completed``
carries the authoritative ``RunResponse``. Terminal types end a stream.

``answer_delta`` events consume ``seq`` values but are never persisted, so a replay has seq gaps
and no draft text. An event whose JSON exceeds ``MAX_EVENT_BYTES`` is replaced by
``run_failed{event_too_large}``.
"""

import re
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, RootModel, field_validator, model_validator

from rag_foundry_contracts.runs import Evidence, RunResponse
from rag_foundry_contracts.source import _Model, check_contract_version

MAX_DELTA_CHARS = 4000
MAX_EVENT_BYTES = 256 * 1024
RUN_EVENTS_CONTRACT_VERSION = "1.2"
ErrorCode = Annotated[str, Field(pattern=r"^[a-z_]{1,64}$")]
StageName = Literal["understanding", "retrieving", "picking", "generating", "checking_citations"]
LEGACY_STAGE_NAMES = frozenset({"retrieving", "generating", "checking_citations"})
UsdString = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,40})?$")]

_USD_STRING_PATTERN = re.compile(r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,40})?$")


def decimal_string(value: Decimal) -> str:
    """Format a finite, non-negative decimal as the run-event USD string type."""
    if not value.is_finite() or value < 0:
        raise ValueError("value must be finite and non-negative")
    result = format(value, "f")
    if _USD_STRING_PATTERN.fullmatch(result) is None:
        raise ValueError("value does not fit the USD string format")
    return result


class RunEventType(StrEnum):
    RUN_STARTED = "run_started"
    STAGE = "stage"
    EVIDENCE = "evidence"
    ANSWER_DELTA = "answer_delta"
    APPROVAL_REQUIRED = "approval_required"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
    RUN_CANCELLED = "run_cancelled"


TERMINAL_EVENT_TYPES = frozenset({RunEventType.RUN_COMPLETED, RunEventType.RUN_FAILED, RunEventType.RUN_CANCELLED})


class EmptyData(_Model):
    """Payload of ``run_started`` and ``run_cancelled``."""


class StageData(_Model):
    name: StageName
    phase: Literal["started", "finished", "failed"] | None = None
    elapsed_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    items_found: int | None = Field(default=None, ge=0, le=1_000_000)
    items_kept: int | None = Field(default=None, ge=0, le=1_000_000)
    files: int | None = Field(default=None, ge=0, le=1_000_000)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    model_profile_id: str | None = Field(default=None, min_length=1, max_length=128)
    cost_usd: UsdString | None = None

    @model_validator(mode="after")
    def _phase_metrics_and_legacy_name(self) -> Self:
        metric_fields = (
            "elapsed_ms",
            "items_found",
            "items_kept",
            "files",
            "input_tokens",
            "output_tokens",
            "model_profile_id",
            "cost_usd",
        )
        if self.phase in (None, "started") and any(getattr(self, field) is not None for field in metric_fields):
            raise ValueError("metrics are only allowed on finished or failed stages")
        if self.phase is None and self.name not in LEGACY_STAGE_NAMES:
            raise ValueError("legacy stage events must use a legacy stage name")
        return self


class EvidenceData(_Model):
    evidence: Evidence


class DeltaData(_Model):
    text: str = Field(min_length=1, max_length=MAX_DELTA_CHARS)


class ApprovalData(_Model):
    approval_id: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=64)
    tool: str = Field(min_length=1, max_length=128)
    status: Literal["pending", "denied", "expired"]


class CompletedData(_Model):
    response: RunResponse


class FailedData(_Model):
    code: ErrorCode
    retryable: bool


class _EventBase(_Model):
    contract_version: str = RUN_EVENTS_CONTRACT_VERSION
    run_id: str = Field(min_length=1, max_length=64)
    seq: int = Field(ge=1)
    at: datetime

    @field_validator("contract_version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        return check_contract_version(value)

    @field_validator("at")
    @classmethod
    def _at_is_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("at must be timezone-aware UTC")
        return value


class RunStartedEvent(_EventBase):
    type: Literal[RunEventType.RUN_STARTED]
    data: EmptyData


class StageEvent(_EventBase):
    type: Literal[RunEventType.STAGE]
    data: StageData


class EvidenceEvent(_EventBase):
    type: Literal[RunEventType.EVIDENCE]
    data: EvidenceData


class AnswerDeltaEvent(_EventBase):
    type: Literal[RunEventType.ANSWER_DELTA]
    data: DeltaData


class ApprovalRequiredEvent(_EventBase):
    type: Literal[RunEventType.APPROVAL_REQUIRED]
    data: ApprovalData


class RunCompletedEvent(_EventBase):
    type: Literal[RunEventType.RUN_COMPLETED]
    data: CompletedData

    @model_validator(mode="after")
    def _same_run_id(self) -> Self:
        if self.data.response.run_id != self.run_id:
            raise ValueError("run_completed response must have the same run_id")
        return self


class RunFailedEvent(_EventBase):
    type: Literal[RunEventType.RUN_FAILED]
    data: FailedData


class RunCancelledEvent(_EventBase):
    type: Literal[RunEventType.RUN_CANCELLED]
    data: EmptyData


AnyRunEvent = Annotated[
    RunStartedEvent
    | StageEvent
    | EvidenceEvent
    | AnswerDeltaEvent
    | ApprovalRequiredEvent
    | RunCompletedEvent
    | RunFailedEvent
    | RunCancelledEvent,
    Field(discriminator="type"),
]


class RunEvent(RootModel[AnyRunEvent]):
    """One streamed run event; the wire shape is the flat object (discriminated on ``type``)."""

    model_config = {"frozen": True}

    @property
    def contract_version(self) -> str:
        return self.root.contract_version

    @property
    def run_id(self) -> str:
        return self.root.run_id

    @property
    def seq(self) -> int:
        return self.root.seq

    @property
    def at(self) -> datetime:
        return self.root.at

    @property
    def type(self) -> RunEventType:
        return self.root.type

    @property
    def data(self) -> _Model:
        return self.root.data

    @property
    def is_terminal(self) -> bool:
        return self.root.type in TERMINAL_EVENT_TYPES
