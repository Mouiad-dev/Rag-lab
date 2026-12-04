"""Run event contract, version 1: the streamed lifecycle of one assistant run.

Additive to the run contract. ``answer_delta`` text is unchecked draft text; ``run_completed``
carries the authoritative ``RunResponse``. Terminal types end a stream.
"""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from rag_foundry_contracts.runs import Evidence, RunResponse
from rag_foundry_contracts.source import CONTRACT_VERSION, _Model, check_contract_version

MAX_DELTA_CHARS = 4000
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


_DATA_FOR_TYPE: dict[RunEventType, type[_Model]] = {
    RunEventType.RUN_STARTED: EmptyData,
    RunEventType.STAGE: StageData,
    RunEventType.EVIDENCE: EvidenceData,
    RunEventType.ANSWER_DELTA: DeltaData,
    RunEventType.APPROVAL_REQUIRED: ApprovalData,
    RunEventType.RUN_COMPLETED: CompletedData,
    RunEventType.RUN_FAILED: FailedData,
    RunEventType.RUN_CANCELLED: EmptyData,
}

RunEventData = EmptyData | StageData | EvidenceData | DeltaData | ApprovalData | CompletedData | FailedData


class RunEvent(_Model):
    contract_version: str = CONTRACT_VERSION
    run_id: str = Field(min_length=1, max_length=64)
    seq: int = Field(ge=1)
    type: RunEventType
    at: datetime
    data: RunEventData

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

    @model_validator(mode="after")
    def _data_matches_type(self) -> Self:
        if type(self.data) is not _DATA_FOR_TYPE[self.type]:
            raise ValueError(f"data does not match event type {self.type.value}")
        if isinstance(self.data, CompletedData) and self.data.response.run_id != self.run_id:
            raise ValueError("run_completed response must have the same run_id")
        return self

    @property
    def is_terminal(self) -> bool:
        return self.type in TERMINAL_EVENT_TYPES
