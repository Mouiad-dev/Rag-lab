"""Project scoped accuracy overview from immutable evaluation records."""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, Query
from rag_foundry_contracts.accuracy import (
    AccuracyOverviewView,
    AccuracyTestView,
    ReviewRowView,
    TechniqueScoreView,
    TrendPointView,
)
from rag_foundry_domain.experiments import ExperimentRun, ExperimentRunSummary

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import UowDep
from rag_foundry_api.experiments import _require_uow


def summarize_record(results: Any) -> dict[str, Any] | None:
    if not isinstance(results, dict):
        return None
    if results.get("format") != "rag-foundry.eval-run-results" or results.get("format_version") != "1":
        return None
    config = results.get("config") or {}
    summaries_all = results.get("summaries") or {}
    if not isinstance(config, dict) or not isinstance(summaries_all, dict):
        return None
    ks = config.get("ks") or []
    available_splits = {item.get("split") for values in summaries_all.values() for item in values}
    split = next((value for value in ("validation", "dev", "held_out") if value in available_splits), None)
    if split is None:
        return None
    techniques = []
    config_techniques = {item.get("label"): item for item in config.get("techniques", [])}
    for label, summaries in (results.get("summaries") or {}).items():
        summary = next((item for item in summaries if item.get("split") == split and item.get("group") == "all"), None)
        if summary is None:
            continue
        has_five = 5 in ks
        techniques.append(
            TechniqueScoreView(
                label=label,
                technique_id=config_techniques.get(label, {}).get("technique_id", ""),
                n_cases=summary.get("n_cases", 0),
                n_answerable=summary.get("n_answerable", 0),
                n_errors=summary.get("n_errors", 0),
                hit_rate_at_5=(summary.get("hit_rate") or {}).get("5") if has_five else None,
                recall_at_5=(summary.get("recall") or {}).get("5") if has_five else None,
                ndcg_at_5=(summary.get("ndcg") or {}).get("5") if has_five else None,
                mrr=summary.get("mrr"),
            )
        )
    if not techniques:
        return None
    review = []
    for case in results.get("cases") or []:
        if case.get("split") != split:
            continue
        rank = case.get("first_relevant_rank")
        if case.get("status") == "error":
            verdict = "error"
        elif case.get("answerable") and rank is None:
            verdict = "not_found"
        elif case.get("answerable") and isinstance(rank, int) and rank > 1:
            verdict = "found_late"
        else:
            continue
        review.append(
            ReviewRowView(
                case_id=case.get("case_id", ""),
                technique_label=case.get("label", ""),
                verdict=verdict,
                first_relevant_rank=rank,
            )
        )
    priority = {"error": 0, "not_found": 1, "found_late": 2}
    review.sort(key=lambda item: (priority[item.verdict], item.case_id))
    return {
        "split": split,
        "techniques": techniques,
        "review": review[:20],
        "faithfulness": None,
        "citation_accuracy": None,
        "abstention_correctness": None,
        "ttft_ms": None,
        "end_to_end_ms": None,
    }


async def get_accuracy(
    project_id: str, auth: Auth, uow: UowDep, dataset_id: str | None = Query(default=None)
) -> AccuracyOverviewView:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    async with factory(read_only=True) as unit:
        rows = await unit.experiments.list_runs(scope, limit=50)
        if dataset_id is not None:
            rows = tuple(row for row in rows if row.dataset_id == dataset_id)
        selected = rows[:8]
        readable: list[tuple[ExperimentRunSummary, AccuracyTestView]] = []
        unreadable = 0
        for summary in selected:
            try:
                record: ExperimentRun = await unit.experiments.get(scope, summary.id)
                values = summarize_record(json.loads(record.results_json))
                view = (
                    AccuracyTestView(
                        experiment_id=summary.id,
                        recorded_at=summary.recorded_at,
                        recorded_by=summary.recorded_by,
                        dataset_id=summary.dataset_id,
                        dataset_version=summary.dataset_version,
                        **values,
                    )
                    if values is not None
                    else None
                )
            except (ValueError, TypeError, AttributeError):
                view = None
            if view is None:
                unreadable += 1
            else:
                readable.append((summary, view))
    readable.sort(key=lambda item: (item[0].recorded_at, item[0].id))
    trend = [
        TrendPointView(
            experiment_id=view.experiment_id,
            recorded_at=view.recorded_at,
            technique_label=view.techniques[0].label,
            hit_rate_at_5=view.techniques[0].hit_rate_at_5,
        )
        for _, view in readable
    ]
    return AccuracyOverviewView(latest=readable[-1][1] if readable else None, trend=trend, unreadable=unreadable)


def register_accuracy_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/accuracy",
        get_accuracy,
        methods=["GET"],
        response_model=AccuracyOverviewView,
    )
