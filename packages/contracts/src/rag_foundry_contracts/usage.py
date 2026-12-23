"""Versioned run cost estimate and monthly usage contract (ADR-0036 D2)."""

from datetime import date, datetime
from typing import Literal

from pydantic import Field, field_validator

from rag_foundry_contracts.run_events import StageName, UsdString
from rag_foundry_contracts.source import _Model

USAGE_CONTRACT_VERSION = "1.1"  # 1.1 is additive: question_cap_usd and blocked_reason on the estimate
_ACCEPTED_VERSIONS = ("1.0", USAGE_CONTRACT_VERSION)


class StepEstimateView(_Model):
    step: StageName
    model_profile_id: str | None = Field(default=None, min_length=1, max_length=128)
    provider: str | None = Field(default=None, min_length=1, max_length=128)
    local: bool | None = None
    max_input_tokens: int | None = Field(default=None, ge=0)
    max_output_tokens: int | None = Field(default=None, ge=0)
    max_usd: UsdString | None


class RunEstimateView(_Model):
    contract_version: Literal["1.0", "1.1"] = USAGE_CONTRACT_VERSION
    steps: tuple[StepEstimateView, ...]
    total_max_usd: UsdString | None
    paid_steps: int = Field(ge=0)
    monthly_cap_usd: UsdString | None
    blocked_by_cap: bool
    question_cap_usd: UsdString | None = None
    blocked_reason: (
        Literal[
            "paid_calls_off",
            "file_text_not_allowed",
            "cost_unbounded",
            "question_cap_reached",
            "monthly_cap_reached",
        ]
        | None
    ) = None

    @field_validator("contract_version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        if value not in _ACCEPTED_VERSIONS:
            raise ValueError("unsupported usage contract version")
        return value


class DailyUsageView(_Model):
    day: date
    cost_usd: UsdString
    questions: int = Field(ge=0)
    unknown_cost: int = Field(ge=0)


class UsageTodayView(_Model):
    cost_usd: UsdString
    questions: int = Field(ge=0)
    unknown_cost: int = Field(ge=0)


class UsageMonthView(_Model):
    cost_usd: UsdString
    questions: int = Field(ge=0)
    unknown_cost: int = Field(ge=0)
    monthly_cap_usd: UsdString | None
    cap_spent_usd: UsdString
    cap_percent: int | None = Field(default=None, ge=0)


class UsageSummaryView(_Model):
    contract_version: Literal["1.0"] = "1.0"
    days: Literal[7, 30]
    who: Literal["mine", "all"]
    today: UsageTodayView
    month: UsageMonthView
    per_question_usd: UsdString | None
    estimate_vs_real_percent: int | None = Field(default=None, ge=0)
    daily: list[DailyUsageView]


class UsageRunItem(_Model):
    run_id: str = Field(min_length=1, max_length=64)
    created_at: datetime
    actor: str = Field(min_length=1, max_length=128)
    question: str = Field(max_length=160)
    status: Literal["answered", "abstained", "ungrounded", "failed", "cancelled"]
    technique_id: str = Field(pattern=r"^[A-Z][0-9]{2}$")
    estimated_max_usd: UsdString | None
    cost_usd: UsdString | None
    model_profile_id: str | None
    local: bool | None


class UsageRunList(_Model):
    items: list[UsageRunItem]
    next_before: datetime | None
    next_before_id: str | None


class UsageStepView(_Model):
    step: Literal["understanding", "retrieving", "picking", "generating", "checking_citations", "other"]
    provider: str | None
    model_profile_id: str | None
    local: bool | None
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cached_tokens: int = Field(ge=0)
    cost_usd: UsdString | None
    estimated_max_usd: UsdString | None


class UsageRunDetail(UsageRunItem):
    steps: list[UsageStepView]
    saved_percent: int | None = None  # negative when the real cost exceeded the estimate
