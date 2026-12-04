"""Run event contract, version 1: the streamed lifecycle of one assistant run.

Additive to the run contract. ``answer_delta`` text is unchecked draft text; ``run_completed``
carries the authoritative ``RunResponse``. Terminal types end a stream.

``answer_delta`` events consume ``seq`` values but are never persisted, so a replay has seq gaps
and no draft text. An event whose JSON exceeds ``MAX_EVENT_BYTES`` is replaced by
``run_failed{event_too_large}``.
"""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, RootModel, field_validator, model_validator

from rag_foundry_contracts.runs import Evidence, RunResponse
from rag_foundry_contracts.source import CONTRACT_VERSION, _Model, check_contract_version

MAX_DELTA_CHARS = 4000
MAX_EVENT_BYTES = 256 * 1024
ErrorCode = Annotated[str, Field(pattern=r"^[a-z_]{1,64}$")]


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
    name: Literal["retrieving", "generating", "checking_citations"]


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
    contract_version: str = CONTRACT_VERSION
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
