"""Pure builder of one run-usage record from stage summaries (ADR-0036 D3, D4)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from rag_foundry_domain.run_usage import QUESTION_PREVIEW_MAX, NewRunUsage, NewRunUsageStep, RunUsageStatus
from rag_foundry_providers.usage import Usage

from rag_foundry_answering.cost_estimate import RunEstimate
from rag_foundry_answering.stages import StageUsage

_ZERO = Decimal(0)


def _row(
    name: str,
    records: Sequence[Usage],
    estimate: RunEstimate | None,
    local_by_profile: Mapping[str, bool],
) -> NewRunUsageStep:
    cost = (
        None
        if any(r.estimated_cost_usd is None for r in records)
        else sum((r.estimated_cost_usd for r in records), _ZERO)
    )
    providers = {r.provider for r in records}
    profiles = {r.profile_id for r in records}
    local: bool | None = None
    if records:
        local = all(local_by_profile.get(r.profile_id) is True for r in records)
    planned = estimate.step(name) if estimate is not None and name != "other" else None  # type: ignore[arg-type]
    return NewRunUsageStep(
        step=name,  # type: ignore[arg-type]
        provider=next(iter(providers)) if len(providers) == 1 else None,
        model_profile_id=next(iter(profiles)) if len(profiles) == 1 else None,
        local=local,
        input_tokens=sum(r.input_tokens for r in records),
        output_tokens=sum(r.output_tokens for r in records),
        cached_tokens=sum(r.cache_read_input_tokens for r in records),
        cost_usd=cost,
        estimated_max_usd=planned.max_usd if planned is not None else None,
    )


def build_run_usage(
    *,
    run_id: str,
    actor: str,
    technique_id: str,
    question: str,
    status: RunUsageStatus,
    summaries: Sequence[StageUsage],
    unclaimed: Sequence[Usage],
    estimate: RunEstimate | None,
    local_by_profile: Mapping[str, bool],
) -> NewRunUsage:
    grouped: dict[str, list[Usage]] = {}
    for summary in summaries:
        grouped.setdefault(summary.name, []).extend(summary.records)
    if unclaimed:
        grouped.setdefault("other", []).extend(unclaimed)
    rows = tuple(_row(name, records, estimate, local_by_profile) for name, records in grouped.items())
    total = None if any(row.cost_usd is None for row in rows) else sum((row.cost_usd for row in rows), _ZERO)
    return NewRunUsage(
        run_id=run_id,
        actor=actor,
        technique_id=technique_id,
        status=status,
        question_preview=question[:QUESTION_PREVIEW_MAX],
        estimated_max_usd=estimate.total_max_usd if estimate is not None else None,
        cost_usd=total,
        steps=rows,
    )
