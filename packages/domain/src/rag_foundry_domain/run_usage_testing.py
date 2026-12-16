"""In-memory run usage repository and reusable contract checks."""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Protocol

from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.run_usage import (
    DailyUsage,
    NewRunUsage,
    NewRunUsageStep,
    RunUsageRecord,
    RunUsageRepository,
    RunUsageSummary,
    UsageTotals,
    require_utc,
    validate_list_args,
)
from rag_foundry_domain.testing import make_scope

BASE_TIME = datetime(2026, 1, 1, tzinfo=UTC)


class InMemoryRunUsageRepository:
    def __init__(self) -> None:
        self._rows: dict[tuple[Scope, str], RunUsageRecord] = {}

    async def record(self, scope: Scope, new: NewRunUsage, now: datetime) -> bool:
        require_utc(now)
        key = (scope, new.run_id)
        if key in self._rows:
            return False
        self._rows[key] = RunUsageRecord(**new.model_dump(), scope=scope, created_at=now)
        return True

    async def get(self, scope: Scope, run_id: str, *, actor: str | None = None) -> RunUsageRecord:
        row = self._rows.get((scope, run_id))
        if row is None or (actor is not None and row.actor != actor):
            raise NotFoundError()
        return row

    async def list_runs(
        self,
        scope: Scope,
        *,
        actor: str | None = None,
        limit: int = 20,
        before: tuple[datetime, str] | None = None,
    ) -> tuple[RunUsageSummary, ...]:
        validate_list_args(limit, before)
        rows = [r for r in self._rows.values() if r.scope == scope and (actor is None or r.actor == actor)]
        rows.sort(key=lambda r: (r.created_at, r.run_id), reverse=True)
        if before is not None:
            rows = [r for r in rows if (r.created_at, r.run_id) < before]
        return tuple(r.summary() for r in rows[:limit])

    async def daily(self, scope: Scope, *, actor: str | None = None, start: date, days: int) -> tuple[DailyUsage, ...]:
        if isinstance(start, datetime) or not isinstance(start, date) or type(days) is not int or not 1 <= days <= 31:
            raise ValueError("invalid daily range")
        rows = [r for r in self._rows.values() if r.scope == scope and (actor is None or r.actor == actor)]
        result = []
        for offset in range(days):
            day = date.fromordinal(start.toordinal() + offset)
            day_rows = [r for r in rows if r.created_at.date() == day]
            result.append(
                DailyUsage(
                    day=day,
                    cost_usd=sum((r.cost_usd for r in day_rows if r.cost_usd is not None), Decimal(0)),
                    questions=len(day_rows),
                    unknown_cost=sum(r.cost_usd is None for r in day_rows),
                )
            )
        return tuple(result)

    async def totals(self, scope: Scope, *, actor: str | None = None, since: datetime, until: datetime) -> UsageTotals:
        require_utc(since)
        require_utc(until)
        if since > until:
            raise ValueError("invalid time range")
        rows = [
            r
            for r in self._rows.values()
            if r.scope == scope and (actor is None or r.actor == actor) and since <= r.created_at < until
        ]
        paired = [
            r for r in rows if r.cost_usd is not None and r.estimated_max_usd is not None and r.estimated_max_usd > 0
        ]
        return UsageTotals(
            cost_usd=sum((r.cost_usd for r in rows if r.cost_usd is not None), Decimal(0)),
            questions=len(rows),
            unknown_cost=sum(r.cost_usd is None for r in rows),
            ratio_cost_usd=sum((r.cost_usd for r in paired if r.cost_usd is not None), Decimal(0)),
            ratio_max_usd=sum((r.estimated_max_usd for r in paired if r.estimated_max_usd is not None), Decimal(0)),
        )

    async def cap_spent(self, scope: Scope, *, since: datetime) -> Decimal:
        require_utc(since)
        return sum(
            (
                r.cost_usd if r.cost_usd is not None else r.estimated_max_usd or Decimal(0)
                for r in self._rows.values()
                if r.scope == scope and r.created_at >= since
            ),
            Decimal(0),
        )

    async def purge_before(self, cutoff: datetime) -> int:
        require_utc(cutoff)
        old = [key for key, row in self._rows.items() if row.created_at < cutoff]
        for key in old:
            del self._rows[key]
        return len(old)


class RunUsageRepoFactory(Protocol):
    def __call__(self) -> Awaitable[RunUsageRepository]: ...


def make_new_run_usage(
    run_id: str = "run-1",
    *,
    actor: str = "actor-1",
    cost_usd: Decimal | None = Decimal("0.000000123"),
    estimated_max_usd: Decimal | None = Decimal("0.000000500"),
    steps: tuple[NewRunUsageStep, ...] = (),
) -> NewRunUsage:
    return NewRunUsage(
        run_id=run_id,
        actor=actor,
        technique_id="T01",
        status="answered",
        question_preview="preview",
        estimated_max_usd=estimated_max_usd,
        cost_usd=cost_usd,
        steps=steps,
    )


async def _not_found(awaitable: Awaitable[object]) -> None:
    try:
        await awaitable
    except NotFoundError:
        return
    raise AssertionError("NotFoundError not raised")


async def check_decimal_duplicate_and_step_order(factory: RunUsageRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    steps = (
        NewRunUsageStep(step="retrieving", input_tokens=1, output_tokens=2, cached_tokens=0),
        NewRunUsageStep(
            step="generating", input_tokens=3, output_tokens=4, cached_tokens=1, model_profile_id="profile", local=True
        ),
    )
    new = make_new_run_usage("decimal", steps=steps)
    assert await repo.record(scope, new, BASE_TIME)
    assert not await repo.record(
        scope,
        make_new_run_usage("decimal", cost_usd=Decimal("9")),
        BASE_TIME + timedelta(days=1),
    )
    got = await repo.get(scope, "decimal", actor="actor-1")
    assert got.cost_usd == Decimal("0.000000123")
    assert got.steps == steps
    (summary,) = await repo.list_runs(scope, actor="actor-1")
    assert summary.model_profile_id == "profile" and summary.local is True


async def check_scope_and_actor_isolation(factory: RunUsageRepoFactory) -> None:
    repo, scope, other = await factory(), make_scope(), make_scope()
    await repo.record(scope, make_new_run_usage("private"), BASE_TIME)
    await _not_found(repo.get(other, "private", actor=None))
    await _not_found(repo.get(scope, "private", actor="stranger"))
    assert await repo.list_runs(scope, actor="stranger") == ()


async def check_list_paging(factory: RunUsageRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    for i in range(5):
        await repo.record(scope, make_new_run_usage(f"run-{i}"), BASE_TIME + timedelta(minutes=i // 2))
    full = await repo.list_runs(scope, actor=None, limit=50)
    assert [(r.created_at, r.run_id) for r in full] == sorted(((r.created_at, r.run_id) for r in full), reverse=True)
    collected = []
    cursor = None
    while True:
        page = await repo.list_runs(scope, actor=None, limit=2, before=cursor)
        if not page:
            break
        collected.extend(page)
        cursor = (page[-1].created_at, page[-1].run_id)
    assert tuple(collected) == full


async def check_daily_zero_fill_and_utc_boundary(factory: RunUsageRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    await repo.record(scope, make_new_run_usage("before"), datetime(2026, 1, 1, 23, 59, 59, tzinfo=UTC))
    await repo.record(scope, make_new_run_usage("after", cost_usd=None), datetime(2026, 1, 2, tzinfo=UTC))
    daily = await repo.daily(scope, actor=None, start=date(2026, 1, 1), days=3)
    assert [row.day for row in daily] == [date(2026, 1, i) for i in (1, 2, 3)]
    assert [(r.questions, r.unknown_cost) for r in daily] == [(1, 0), (1, 1), (0, 0)]
    assert [r.cost_usd for r in daily] == [Decimal("0.000000123"), Decimal(0), Decimal(0)]


async def check_aggregates_respect_actor_and_scope(factory: RunUsageRepoFactory) -> None:
    repo, scope, other = await factory(), make_scope(), make_scope()
    day = date(2026, 1, 1)
    await repo.record(scope, make_new_run_usage("mine", cost_usd=Decimal("1")), BASE_TIME)
    await repo.record(
        scope,
        make_new_run_usage("theirs", actor="another", cost_usd=Decimal("2"), estimated_max_usd=Decimal("4")),
        BASE_TIME,
    )
    await repo.record(
        other,
        make_new_run_usage("foreign", cost_usd=Decimal("8"), estimated_max_usd=Decimal("16")),
        BASE_TIME,
    )
    until = BASE_TIME + timedelta(days=1)
    (mine_day,) = await repo.daily(scope, actor="actor-1", start=day, days=1)
    assert (mine_day.cost_usd, mine_day.questions) == (Decimal("1"), 1)
    (all_day,) = await repo.daily(scope, actor=None, start=day, days=1)
    assert (all_day.cost_usd, all_day.questions) == (Decimal("3"), 2)
    (none_day,) = await repo.daily(scope, actor="stranger", start=day, days=1)
    assert (none_day.cost_usd, none_day.questions) == (Decimal(0), 0)
    mine = await repo.totals(scope, actor="actor-1", since=BASE_TIME, until=until)
    assert (mine.cost_usd, mine.questions, mine.ratio_max_usd) == (Decimal("1"), 1, Decimal("0.000000500"))
    everyone = await repo.totals(scope, actor=None, since=BASE_TIME, until=until)
    assert (everyone.cost_usd, everyone.questions) == (Decimal("3"), 2)
    assert await repo.cap_spent(scope, since=BASE_TIME) == Decimal("3")
    assert await repo.cap_spent(other, since=BASE_TIME) == Decimal("8")
    assert await repo.cap_spent(scope, since=until) == Decimal(0)


async def check_totals_unknown_cost_and_ratio(factory: RunUsageRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    await repo.record(scope, make_new_run_usage("known"), BASE_TIME)
    await repo.record(scope, make_new_run_usage("unknown", cost_usd=None, estimated_max_usd=Decimal("2")), BASE_TIME)
    await repo.record(
        scope,
        make_new_run_usage("zero-max", cost_usd=Decimal("3"), estimated_max_usd=Decimal("0")),
        BASE_TIME,
    )
    totals = await repo.totals(scope, actor=None, since=BASE_TIME, until=BASE_TIME + timedelta(days=1))
    assert totals.cost_usd == Decimal("3.000000123")
    assert totals.questions == 3 and totals.unknown_cost == 1
    assert totals.ratio_cost_usd == Decimal("0.000000123")
    assert totals.ratio_max_usd == Decimal("0.000000500")


async def check_cap_spent_coalesces(factory: RunUsageRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    await repo.record(
        scope,
        make_new_run_usage("actual", cost_usd=Decimal("2"), estimated_max_usd=Decimal("5")),
        BASE_TIME,
    )
    await repo.record(
        scope,
        make_new_run_usage("estimate", actor="another", cost_usd=None, estimated_max_usd=Decimal("3")),
        BASE_TIME,
    )
    await repo.record(scope, make_new_run_usage("zero", cost_usd=None, estimated_max_usd=None), BASE_TIME)
    assert await repo.cap_spent(scope, since=BASE_TIME) == Decimal("5")


async def check_purge_before_all_tenants(factory: RunUsageRepoFactory) -> None:
    repo, scope, other = await factory(), make_scope(), make_scope()
    cutoff = BASE_TIME + timedelta(days=1)
    await repo.record(scope, make_new_run_usage("old"), BASE_TIME)
    await repo.record(other, make_new_run_usage("old-other"), BASE_TIME - timedelta(days=1))
    await repo.record(scope, make_new_run_usage("kept"), cutoff)
    assert await repo.purge_before(cutoff) == 2
    assert [row.run_id for row in await repo.list_runs(scope, actor=None)] == ["kept"]
    assert await repo.list_runs(other, actor=None) == ()
    assert await repo.get(scope, "kept", actor=None)


RUN_USAGE_REPOSITORY_CHECKS = (
    check_decimal_duplicate_and_step_order,
    check_scope_and_actor_isolation,
    check_list_paging,
    check_daily_zero_fill_and_utc_boundary,
    check_totals_unknown_cost_and_ratio,
    check_aggregates_respect_actor_and_scope,
    check_cap_spent_coalesces,
    check_purge_before_all_tenants,
)
