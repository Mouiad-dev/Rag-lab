"""Read-only usage history: summary, recent questions and one run (ADR-0036 D2, D5-D7)."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query
from rag_foundry_contracts.run_events import decimal_string
from rag_foundry_contracts.usage import (
    DailyUsageView,
    UsageMonthView,
    UsageRunDetail,
    UsageRunItem,
    UsageRunList,
    UsageStepView,
    UsageSummaryView,
    UsageTodayView,
)
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.run_usage import MonthlyCapSource, NoMonthlyCap, RunUsageSummary, month_start

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import ContainerDep, UowDep, get_clock
from rag_foundry_api.errors import api_error

_NOT_FOUND = (404, "not_found", "not found")
_MONEY_PLACES = Decimal(1).scaleb(-10)
_HUNDRED = Decimal(100)
_NO_CAP = NoMonthlyCap()

Who = Literal["mine", "all"]


def get_utc_now() -> datetime:
    return get_clock()()


UtcNowDep = Annotated[datetime, Depends(get_utc_now)]


def _cap_source(container: ContainerDep) -> MonthlyCapSource:
    return container.cap_source if container is not None else _NO_CAP


CapSourceDep = Annotated[MonthlyCapSource, Depends(_cap_source)]


def _require_uow(uow: UowDep):
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return uow


def _actor(auth, who: Who) -> str | None:
    if who == "all":
        if "admin" not in auth.roles:
            raise api_error(403, "forbidden", "admin role required")
        return None
    return auth.actor_id


def _usd(value: Decimal | None) -> str | None:
    return None if value is None else decimal_string(value)


def _money(value: Decimal) -> str:
    return decimal_string(value.quantize(_MONEY_PLACES, rounding=ROUND_HALF_UP))


def _percent(numerator: Decimal, denominator: Decimal) -> int:
    return int((numerator / denominator * _HUNDRED).to_integral_value(rounding=ROUND_HALF_UP))


def _item(row: RunUsageSummary) -> UsageRunItem:
    return UsageRunItem(
        run_id=row.run_id,
        created_at=row.created_at,
        actor=row.actor,
        question=row.question_preview,
        status=row.status,
        technique_id=row.technique_id,
        estimated_max_usd=_usd(row.estimated_max_usd),
        cost_usd=_usd(row.cost_usd),
        model_profile_id=row.model_profile_id,
        local=row.local,
    )


async def usage_summary(
    project_id: str,
    auth: Auth,
    uow: UowDep,
    now: UtcNowDep,
    cap_source: CapSourceDep,
    days: Annotated[int, Query()] = 7,
    who: Who = "mine",
) -> UsageSummaryView:
    scope = auth.scope_for(project_id)
    if days not in (7, 30):
        raise api_error(422, "invalid_days", "days must be 7 or 30")
    factory = _require_uow(uow)
    actor = _actor(auth, who)
    midnight = datetime.combine(now.date(), time(), tzinfo=UTC)
    until = now + timedelta(microseconds=1)  # totals() excludes the upper bound
    start_day = midnight.date() - timedelta(days=days - 1)
    month_since = month_start(now)
    async with factory(read_only=True) as unit:
        daily = await unit.run_usage.daily(scope, actor=actor, start=start_day, days=days)
        today = await unit.run_usage.totals(scope, actor=actor, since=midnight, until=until)
        month = await unit.run_usage.totals(scope, actor=actor, since=month_since, until=until)
        ranged = await unit.run_usage.totals(
            scope,
            actor=actor,
            since=datetime.combine(start_day, time(), tzinfo=UTC),
            until=until,
        )
        cap_spent = await unit.run_usage.cap_spent(scope, since=month_since)
    cap = await cap_source.monthly_cap(scope)
    range_cost = sum((d.cost_usd for d in daily), Decimal(0))
    known = sum(d.questions - d.unknown_cost for d in daily)
    per_question = _money(range_cost / known) if known else None
    ratio = _percent(ranged.ratio_cost_usd, ranged.ratio_max_usd) if ranged.ratio_max_usd > 0 else None
    return UsageSummaryView(
        days=7 if days == 7 else 30,
        who=who,
        today=UsageTodayView(
            cost_usd=decimal_string(today.cost_usd), questions=today.questions, unknown_cost=today.unknown_cost
        ),
        month=UsageMonthView(
            cost_usd=decimal_string(month.cost_usd),
            questions=month.questions,
            unknown_cost=month.unknown_cost,
            monthly_cap_usd=_usd(cap),
            cap_spent_usd=decimal_string(cap_spent),
            cap_percent=_percent(cap_spent, cap) if cap is not None and cap > 0 else None,
        ),
        per_question_usd=per_question,
        estimate_vs_real_percent=ratio,
        daily=[
            DailyUsageView(
                day=d.day, cost_usd=decimal_string(d.cost_usd), questions=d.questions, unknown_cost=d.unknown_cost
            )
            for d in daily
        ],
    )


async def usage_runs(
    project_id: str,
    auth: Auth,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    before: datetime | None = None,
    before_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    who: Who = "mine",
) -> UsageRunList:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    actor = _actor(auth, who)
    if (before is None) != (before_id is None):
        raise api_error(422, "invalid_cursor", "before and before_id must be given together")
    cursor: tuple[datetime, str] | None = None
    if before is not None and before_id is not None:
        if before.utcoffset() != timedelta(0):
            raise api_error(422, "invalid_cursor", "invalid cursor")
        cursor = (before.astimezone(UTC), before_id)
    async with factory(read_only=True) as unit:
        rows = await unit.run_usage.list_runs(scope, actor=actor, limit=limit, before=cursor)
    items = [_item(row) for row in rows]
    if len(rows) == limit:
        return UsageRunList(items=items, next_before=rows[-1].created_at, next_before_id=rows[-1].run_id)
    return UsageRunList(items=items, next_before=None, next_before_id=None)


async def usage_run(project_id: str, run_id: str, auth: Auth, uow: UowDep) -> UsageRunDetail:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    actor = None if "admin" in auth.roles else auth.actor_id
    try:
        async with factory(read_only=True) as unit:
            record = await unit.run_usage.get(scope, run_id, actor=actor)
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    saved = None
    if record.estimated_max_usd is not None and record.estimated_max_usd > 0 and record.cost_usd is not None:
        saved = _percent(record.estimated_max_usd - record.cost_usd, record.estimated_max_usd)
        # Negative when the real cost broke the upper bound; shown as is, never clamped.
    base = _item(record.summary())
    return UsageRunDetail(
        **base.model_dump(),
        steps=[
            UsageStepView(
                step=s.step,
                provider=s.provider,
                model_profile_id=s.model_profile_id,
                local=s.local,
                input_tokens=s.input_tokens,
                output_tokens=s.output_tokens,
                cached_tokens=s.cached_tokens,
                cost_usd=_usd(s.cost_usd),
                estimated_max_usd=_usd(s.estimated_max_usd),
            )
            for s in record.steps
        ],
        saved_percent=saved,
    )


def register_usage_routes(app: FastAPI) -> None:
    base = "/api/v1/projects/{project_id}/usage"
    app.add_api_route(base + "/summary", usage_summary, methods=["GET"], response_model=UsageSummaryView)
    app.add_api_route(base + "/runs", usage_runs, methods=["GET"], response_model=UsageRunList)
    app.add_api_route(base + "/runs/{run_id}", usage_run, methods=["GET"], response_model=UsageRunDetail)
