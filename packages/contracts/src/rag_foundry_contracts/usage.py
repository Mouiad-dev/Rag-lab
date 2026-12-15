"""Versioned run cost estimate and monthly usage contract (ADR-0036 D2)."""

from typing import Literal

from pydantic import Field, field_validator

from rag_foundry_contracts.run_events import StageName, UsdString
from rag_foundry_contracts.source import _Model

USAGE_CONTRACT_VERSION = "1.0"


class StepEstimateView(_Model):
    step: StageName
    model_profile_id: str | None = Field(default=None, min_length=1, max_length=128)
    provider: str | None = Field(default=None, min_length=1, max_length=128)
    local: bool | None = None
    max_input_tokens: int | None = Field(default=None, ge=0)
    max_output_tokens: int | None = Field(default=None, ge=0)
    max_usd: UsdString | None


class RunEstimateView(_Model):
    contract_version: Literal["1.0"] = USAGE_CONTRACT_VERSION
    steps: tuple[StepEstimateView, ...]
    total_max_usd: UsdString | None
    paid_steps: int = Field(ge=0)
    monthly_cap_usd: UsdString | None
    blocked_by_cap: bool

    @field_validator("contract_version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        if value != USAGE_CONTRACT_VERSION:
            raise ValueError("unsupported usage contract version")
        return value
