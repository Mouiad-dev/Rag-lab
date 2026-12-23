"""Versioned user-controls contract: effective values, who may change them, write body (ADR-0037 D4-D6)."""

from typing import Literal

from pydantic import Field, StrictBool, StrictStr

from rag_foundry_contracts.source import _Model
from rag_foundry_contracts.usage import RunEstimateView

CONTROLS_CONTRACT_VERSION = "1.0"

Value = bool | str | None


class ControlItemView(_Model):
    id: str = Field(min_length=1, max_length=64)
    group: str = Field(min_length=1, max_length=32)
    kind: Literal["switch", "choice", "money"]
    value: Value
    default: Value
    choices: list[str] = Field(max_length=16)
    max_usd: str | None = None
    source: Literal["default", "unset", "project", "user"]
    locked: bool
    project_value: Value
    user_value: Value
    runtime_value: str | None = None
    project_only: bool
    applies: Literal["ask", "tests_only", "next_index"]
    can_change: bool


class ControlsView(_Model):
    contract_version: Literal["1.0"] = CONTROLS_CONTRACT_VERSION
    can_admin: bool
    items: list[ControlItemView]


class ControlWrite(_Model):
    target: Literal["me", "project"]
    value: StrictBool | StrictStr | None = None
    locked: StrictBool | None = None


class ControlsWriteResult(ControlsView):
    reindex_needed: bool


class NextQuestionEstimateView(_Model):
    contract_version: Literal["1.0"] = CONTROLS_CONTRACT_VERSION
    estimate: RunEstimateView
    data_location: Literal["this_computer", "online"]
