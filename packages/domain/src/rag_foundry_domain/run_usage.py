"""Scoped, immutable usage records for completed runs."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StrictInt

from rag_foundry_domain.documents import Scope, UtcDatetime

UsageStep = Literal["understanding", "retrieving", "picking", "generating", "checking_citations", "other"]
RunUsageStatus = Literal["answered", "abstained", "ungrounded", "failed", "cancelled"]
QUESTION_PREVIEW_MAX = 160
LIST_LIMIT_MAX = 50

_FROZEN = ConfigDict(frozen=True, extra="forbid")
_NonNegativeInt = Annotated[StrictInt, Field(ge=0)]


def _reject_float(value: object) -> object:
    if isinstance(value, float):
        raise ValueError("must be a Decimal")
    return value


def _finite_nonnegative(value: Decimal) -> Decimal:
    if not value.is_finite() or value < 0:
        raise ValueError("must be finite and non-negative")
    return value


UsageDecimal = Annotated[Decimal, BeforeValidator(_reject_float), AfterValidator(_finite_nonnegative)]
_UniqueSteps = AfterValidator(lambda values: _unique_steps(values))


def _unique_steps(values: tuple[object, ...]) -> tuple[object, ...]:
    if len({getattr(value, "step", value) for value in values}) != len(values):
        raise ValueError("duplicate steps")
    return values


class NewRunUsageStep(BaseModel):
    model_config = _FROZEN
    step: UsageStep
    provider: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    model_profile_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    local: bool | None = None
    input_tokens: _NonNegativeInt
    output_tokens: _NonNegativeInt
    cached_tokens: _NonNegativeInt
    cost_usd: UsageDecimal | None = None
    estimated_max_usd: UsageDecimal | None = None


class NewRunUsage(BaseModel):
    model_config = _FROZEN
    run_id: Annotated[str, Field(min_length=1, max_length=64)]
    actor: Annotated[str, Field(min_length=1, max_length=128)]
    technique_id: Annotated[str, Field(pattern=r"^[A-Z][0-9]{2}$")]
    status: RunUsageStatus
    question_preview: Annotated[str, Field(max_length=QUESTION_PREVIEW_MAX)]
    estimated_max_usd: UsageDecimal | None = None
    cost_usd: UsageDecimal | None = None
    steps: Annotated[tuple[NewRunUsageStep, ...], Field(max_length=8), _UniqueSteps] = ()


class RunUsageRecord(NewRunUsage):
    scope: Scope
    created_at: UtcDatetime

    def summary(self) -> RunUsageSummary:
        generating = next((step for step in self.steps if step.step == "generating"), None)
        return RunUsageSummary(
            **self.model_dump(exclude={"steps"}),
            model_profile_id=generating.model_profile_id if generating else None,
            local=generating.local if generating else None,
        )


class RunUsageSummary(BaseModel):
    model_config = _FROZEN
    run_id: Annotated[str, Field(min_length=1, max_length=64)]
    actor: Annotated[str, Field(min_length=1, max_length=128)]
    technique_id: Annotated[str, Field(pattern=r"^[A-Z][0-9]{2}$")]
    status: RunUsageStatus
    question_preview: Annotated[str, Field(max_length=QUESTION_PREVIEW_MAX)]
    estimated_max_usd: UsageDecimal | None = None
    cost_usd: UsageDecimal | None = None
    scope: Scope
    created_at: UtcDatetime
    model_profile_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    local: bool | None = None


class DailyUsage(BaseModel):
    model_config = _FROZEN
    day: date
    cost_usd: UsageDecimal
    questions: _NonNegativeInt
    unknown_cost: _NonNegativeInt


class UsageTotals(BaseModel):
    model_config = _FROZEN
    cost_usd: UsageDecimal
    questions: _NonNegativeInt
    unknown_cost: _NonNegativeInt
    ratio_cost_usd: UsageDecimal
    ratio_max_usd: UsageDecimal


def require_utc(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != UTC.utcoffset(value):
        raise ValueError("datetime must be timezone-aware UTC")


def validate_list_args(limit: int, before: tuple[datetime, str] | None) -> None:
    if type(limit) is not int or not 1 <= limit <= LIST_LIMIT_MAX:
        raise ValueError("invalid limit")
    if before is not None:
        if not isinstance(before, tuple) or len(before) != 2:
            raise ValueError("invalid cursor")
        stamp, run_id = before
        require_utc(stamp)
        if not isinstance(run_id, str) or not 1 <= len(run_id) <= 64:
            raise ValueError("invalid cursor")


@runtime_checkable
class RunUsageRepository(Protocol):
    async def record(self, scope: Scope, new: NewRunUsage, now: datetime) -> bool: ...

    async def get(self, scope: Scope, run_id: str, *, actor: str | None) -> RunUsageRecord: ...

    async def list_runs(
        self,
        scope: Scope,
        *,
        actor: str | None,
        limit: int = 20,
        before: tuple[datetime, str] | None = None,
    ) -> tuple[RunUsageSummary, ...]: ...

    async def daily(self, scope: Scope, *, actor: str | None, start: date, days: int) -> tuple[DailyUsage, ...]: ...

    async def totals(self, scope: Scope, *, actor: str | None, since: datetime, until: datetime) -> UsageTotals: ...

    async def cap_spent(self, scope: Scope, *, since: datetime) -> Decimal: ...

    async def purge_before(self, cutoff: datetime) -> int: ...


@runtime_checkable
class MonthlyCapSource(Protocol):
    async def monthly_cap(self, scope: Scope) -> Decimal | None: ...


class NoMonthlyCap:
    async def monthly_cap(self, scope: Scope) -> None:
        return None


def month_start(now: datetime) -> datetime:
    require_utc(now)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
