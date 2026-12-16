"""SQL implementation of the run usage repository (ADR-0036)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.run_usage import (
    DailyUsage,
    NewRunUsage,
    NewRunUsageStep,
    RunUsageRecord,
    RunUsageSummary,
    UsageTotals,
    require_utc,
    validate_list_args,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write

_RUN_COLUMNS = "run_id, actor, technique_id, status, question_preview, estimated_max_usd, cost_usd, created_at"
_SCOPE = "tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid)"
_ZERO = Decimal(0)


def _uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _sqlstate(exc: IntegrityError) -> str | None:
    return getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)


def _run_fields(scope: Scope, row: Any) -> dict[str, Any]:
    return {
        "run_id": row["run_id"],
        "actor": row["actor"],
        "technique_id": row["technique_id"],
        "status": row["status"],
        "question_preview": row["question_preview"],
        "estimated_max_usd": row["estimated_max_usd"],
        "cost_usd": row["cost_usd"],
        "scope": scope,
        "created_at": row["created_at"].astimezone(UTC),
    }


class SqlRunUsageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _ids(scope: Scope) -> tuple[str, str] | None:
        tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
        return None if tenant is None or project is None else (tenant, project)

    def _params(self, scope: Scope, actor: str | None) -> tuple[dict[str, Any], str] | None:
        ids = self._ids(scope)
        if ids is None:
            return None
        params: dict[str, Any] = {"t": ids[0], "p": ids[1]}
        clause = _SCOPE
        if actor is not None:
            params["actor"] = actor
            clause += " AND actor = :actor"
        return params, clause

    async def record(self, scope: Scope, new: NewRunUsage, now: datetime) -> bool:
        require_utc(now)
        ids = self._ids(scope)
        if ids is None:
            raise NotFoundError()
        try:
            async with write(self._session) as session:
                inserted = await session.scalar(
                    text("""INSERT INTO run_usage_runs
                        (tenant_id, project_id, run_id, actor, technique_id, status, question_preview,
                         estimated_max_usd, cost_usd, created_at)
                        VALUES (CAST(:t AS uuid), CAST(:p AS uuid), :run_id, :actor, :technique, :status, :preview,
                         :est, :cost, :now)
                        ON CONFLICT (tenant_id, project_id, run_id) DO NOTHING RETURNING run_id"""),
                    {
                        "t": ids[0],
                        "p": ids[1],
                        "run_id": new.run_id,
                        "actor": new.actor,
                        "technique": new.technique_id,
                        "status": new.status,
                        "preview": new.question_preview,
                        "est": new.estimated_max_usd,
                        "cost": new.cost_usd,
                        "now": now,
                    },
                )
                if inserted is None:
                    return False
                for ordinal, step in enumerate(new.steps):
                    await session.execute(
                        text("""INSERT INTO run_usage
                            (tenant_id, project_id, run_id, step, provider, model_profile_id, local, input_tokens,
                             output_tokens, cached_tokens, cost_usd, estimated_max_usd, ordinal, created_at)
                            VALUES (CAST(:t AS uuid), CAST(:p AS uuid), :run_id, :step, :provider, :profile, :local,
                             :inp, :out, :cached, :cost, :est, :ordinal, :now)"""),
                        {
                            "t": ids[0],
                            "p": ids[1],
                            "run_id": new.run_id,
                            "step": step.step,
                            "provider": step.provider,
                            "profile": step.model_profile_id,
                            "local": step.local,
                            "inp": step.input_tokens,
                            "out": step.output_tokens,
                            "cached": step.cached_tokens,
                            "cost": step.cost_usd,
                            "est": step.estimated_max_usd,
                            "ordinal": ordinal,
                            "now": now,
                        },
                    )
        except IntegrityError as exc:
            if _sqlstate(exc) == "23503":
                raise NotFoundError() from None
            raise
        return True

    async def get(self, scope: Scope, run_id: str, *, actor: str | None = None) -> RunUsageRecord:
        built = self._params(scope, actor)
        if built is None or not isinstance(run_id, str):
            raise NotFoundError()
        params, clause = built
        params["run_id"] = run_id
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(f"SELECT {_RUN_COLUMNS} FROM run_usage_runs WHERE {clause} AND run_id = :run_id"),
                        params,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise NotFoundError()
            step_rows = (
                (
                    await session.execute(
                        text(
                            "SELECT step, provider, model_profile_id, local, input_tokens, output_tokens, "
                            f"cached_tokens, cost_usd, estimated_max_usd FROM run_usage WHERE {_SCOPE} "
                            "AND run_id = :run_id ORDER BY ordinal"
                        ),
                        {"t": params["t"], "p": params["p"], "run_id": run_id},
                    )
                )
                .mappings()
                .all()
            )
        steps = tuple(NewRunUsageStep(**dict(step_row)) for step_row in step_rows)
        return RunUsageRecord(**_run_fields(scope, row), steps=steps)

    async def list_runs(
        self,
        scope: Scope,
        *,
        actor: str | None = None,
        limit: int = 20,
        before: tuple[datetime, str] | None = None,
    ) -> tuple[RunUsageSummary, ...]:
        validate_list_args(limit, before)
        built = self._params(scope, actor)
        if built is None:
            return ()
        params, clause = built
        params["limit"] = limit
        if before is not None:
            clause += " AND (created_at, run_id) < (:before_at, :before_id)"
            params |= {"before_at": before[0], "before_id": before[1]}
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_RUN_COLUMNS}, ("
                            "SELECT u.model_profile_id FROM run_usage u WHERE u.tenant_id = r.tenant_id "
                            "AND u.project_id = r.project_id AND u.run_id = r.run_id AND u.step = 'generating'"
                            ") AS gen_profile, ("
                            "SELECT u.local FROM run_usage u WHERE u.tenant_id = r.tenant_id "
                            "AND u.project_id = r.project_id AND u.run_id = r.run_id AND u.step = 'generating'"
                            f") AS gen_local FROM run_usage_runs r WHERE {clause} "
                            "ORDER BY created_at DESC, run_id DESC LIMIT :limit"
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
        return tuple(
            RunUsageSummary(**_run_fields(scope, row), model_profile_id=row["gen_profile"], local=row["gen_local"])
            for row in rows
        )

    async def daily(self, scope: Scope, *, actor: str | None = None, start: date, days: int) -> tuple[DailyUsage, ...]:
        if isinstance(start, datetime) or not isinstance(start, date) or type(days) is not int or not 1 <= days <= 31:
            raise ValueError("invalid daily range")
        end = date.fromordinal(start.toordinal() + days - 1)
        found: dict[date, Any] = {}
        built = self._params(scope, actor)
        if built is not None:
            params, clause = built
            params |= {"start": start, "end": end}
            async with read(self._session) as session:
                rows = (
                    (
                        await session.execute(
                            text(
                                "SELECT (created_at AT TIME ZONE 'UTC')::date AS day, "
                                "coalesce(sum(cost_usd), 0) AS cost, count(*) AS questions, "
                                "count(*) FILTER (WHERE cost_usd IS NULL) AS unknown "
                                f"FROM run_usage_runs WHERE {clause} "
                                "AND (created_at AT TIME ZONE 'UTC')::date BETWEEN :start AND :end GROUP BY 1"
                            ),
                            params,
                        )
                    )
                    .mappings()
                    .all()
                )
            found = {row["day"]: row for row in rows}
        result = []
        for offset in range(days):
            day = date.fromordinal(start.toordinal() + offset)
            row = found.get(day)
            result.append(
                DailyUsage(
                    day=day,
                    cost_usd=_ZERO if row is None else row["cost"],
                    questions=0 if row is None else row["questions"],
                    unknown_cost=0 if row is None else row["unknown"],
                )
            )
        return tuple(result)

    async def totals(self, scope: Scope, *, actor: str | None = None, since: datetime, until: datetime) -> UsageTotals:
        require_utc(since)
        require_utc(until)
        if since > until:
            raise ValueError("invalid time range")
        built = self._params(scope, actor)
        if built is None:
            return UsageTotals(cost_usd=_ZERO, questions=0, unknown_cost=0, ratio_cost_usd=_ZERO, ratio_max_usd=_ZERO)
        params, clause = built
        params |= {"since": since, "until": until}
        paired = "cost_usd IS NOT NULL AND estimated_max_usd IS NOT NULL AND estimated_max_usd > 0"
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(
                            "SELECT coalesce(sum(cost_usd), 0) AS cost, count(*) AS questions, "
                            "count(*) FILTER (WHERE cost_usd IS NULL) AS unknown, "
                            f"coalesce(sum(cost_usd) FILTER (WHERE {paired}), 0) AS ratio_cost, "
                            f"coalesce(sum(estimated_max_usd) FILTER (WHERE {paired}), 0) AS ratio_max "
                            f"FROM run_usage_runs WHERE {clause} AND created_at >= :since AND created_at < :until"
                        ),
                        params,
                    )
                )
                .mappings()
                .one()
            )
        return UsageTotals(
            cost_usd=row["cost"],
            questions=row["questions"],
            unknown_cost=row["unknown"],
            ratio_cost_usd=row["ratio_cost"],
            ratio_max_usd=row["ratio_max"],
        )

    async def cap_spent(self, scope: Scope, *, since: datetime) -> Decimal:
        require_utc(since)
        built = self._params(scope, None)
        if built is None:
            return _ZERO
        params, clause = built
        params["since"] = since
        async with read(self._session) as session:
            value = await session.scalar(
                text(
                    "SELECT coalesce(sum(coalesce(cost_usd, estimated_max_usd, 0)), 0) "
                    f"FROM run_usage_runs WHERE {clause} AND created_at >= :since"
                ),
                params,
            )
        return Decimal(value)

    async def purge_before(self, cutoff: datetime) -> int:
        require_utc(cutoff)
        async with write(self._session) as session:
            result = await session.execute(
                text("DELETE FROM run_usage_runs WHERE created_at < :cutoff"), {"cutoff": cutoff}
            )
        return int(result.rowcount)  # type: ignore[attr-defined]
