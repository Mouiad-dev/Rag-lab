"""Project scoped accuracy overview from immutable evaluation records."""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import FastAPI, Query, Request
from rag_foundry_contracts.accuracy import (
    AccuracyOverviewView,
    AccuracyTestView,
    AnswerCheckView,
    ReviewRowView,
    TechniqueScoreView,
    TestRunEstimateView,
    TestRunRequest,
    TestRunStart,
    TestSetView,
    TrendPointView,
)
from rag_foundry_contracts.run_events import UsdString
from rag_foundry_core.settings import load_settings
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.controls import StoredControl, resolve_controls
from rag_foundry_domain.controls_service import ControlsMonthlyCap
from rag_foundry_domain.experiments import ExperimentRun, ExperimentRunSummary
from rag_foundry_domain.indexing import IndexState
from rag_foundry_evaluation.answer_checks import AnswerChecks, read_answer_checks, summarize_answers
from rag_foundry_evaluation.dataset import dataset_sha256
from rag_foundry_evaluation.test_sets import TestSetStore
from rag_foundry_jobs.experiment_run import (
    EXPERIMENT_RUN_JOB_TYPE,
    experiment_run_idempotency_key,
)
from rag_foundry_jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_jobs.ports import JobError
from rag_foundry_providers.adapters.ollama import ollama_embedding_profile
from rag_foundry_providers.budget import worst_case_embed_cost
from rag_foundry_providers.errors import UnboundedCostError

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import JobsDep, SettingsDep, UowDep
from rag_foundry_api.errors import api_error
from rag_foundry_api.experiments import _require_uow
from rag_foundry_api.views import JobAccepted

_REVIEW_ORDER = (
    "error",
    "answer_failed",
    "should_decline",
    "answer_not_backed",
    "source_wrong",
    "withheld",
    "declined",
    "not_found",
    "found_late",
)


def _answer_review(checks: AnswerChecks, split: str, label: str) -> list[ReviewRowView]:
    """One row per question whose answer needs a look: the most serious finding only."""
    review = []
    for row in checks.rows:
        if row.split != split:
            continue
        if row.status == "error":
            verdict = "answer_failed"
        elif row.status == "withheld":
            verdict = "withheld"
        elif not row.answerable and row.status == "answered":
            verdict = "should_decline"
        elif row.support in ("unsupported", "partially_supported"):
            verdict = "answer_not_backed"
        elif row.citations_right < row.citations:
            verdict = "source_wrong"
        elif row.answerable and row.status == "abstained":
            verdict = "declined"
        else:
            continue
        review.append(
            ReviewRowView(case_id=row.case_id, technique_label=label, verdict=verdict, first_relevant_rank=None)
        )
    return review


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
    # Records written before P11.9-04 have no split in their rows. It is known only when the run had one split;
    # otherwise the rows are left out, because mixing splits would not match the scores above.
    only_split = split if len(available_splits) == 1 else None
    for case in results.get("cases") or []:
        if case.get("split", only_split) != split:
            continue
        metrics = case.get("metrics") or {}
        answerable, rank = metrics.get("answerable"), metrics.get("first_relevant_rank")
        if case.get("status") == "error":
            verdict = "error"
        elif answerable and rank is None:
            verdict = "not_found"
        elif answerable and isinstance(rank, int) and rank > 1:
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
    checks = read_answer_checks(results)
    answers = None if checks is None else summarize_answers(checks, split)
    if checks is not None:
        review += _answer_review(checks, split, techniques[0].label)
    review.sort(key=lambda item: (_REVIEW_ORDER.index(item.verdict), item.case_id))
    return {
        "split": split,
        "techniques": techniques,
        "review": review[:20],
        "answers": None
        if answers is None
        else AnswerCheckView(**answers.model_dump(include=set(AnswerCheckView.model_fields))),
        "faithfulness": None if answers is None else answers.faithfulness,
        "citation_accuracy": None if answers is None else answers.citation_accuracy,
        "abstention_correctness": None if answers is None else answers.abstention_correctness,
        "ttft_ms": None,
        "end_to_end_ms": None if answers is None else answers.median_answer_ms,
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


def _test_sets(request: Request) -> TestSetStore:
    configured = getattr(request.app.state, "test_set_store", None)
    if isinstance(configured, TestSetStore):
        return configured
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        settings = load_settings()
    return TestSetStore(settings.test_sets_dir)


def _test_embedding_profile(request: Request):
    return getattr(request.app.state, "test_run_embedding_profile", None) or ollama_embedding_profile()


def _scope_or_404(auth: Auth, project_id: str):
    try:
        return auth.scope_for(project_id)
    except (NotFoundError, ValueError):
        raise api_error(404, "not_found", "not found") from None


async def list_test_sets(project_id: str, request: Request, auth: Auth) -> list[TestSetView]:
    scope = _scope_or_404(auth, project_id)
    return [TestSetView(**item.model_dump()) for item in _test_sets(request).list(scope)]


def _money(value: Decimal | None) -> UsdString | None:
    return None if value is None else format(value, "f")  # type: ignore[return-value]


def estimate_test_run(
    dataset,
    *,
    index_version_id: str = "",
    technique_id: str,
    embedding_profile,
    paid_calls_on: bool,
    monthly_cap_usd: Decimal | None,
    cap_spent_usd: Decimal,
) -> TestRunEstimateView:
    """Pure upper-bound estimate and gates for the retrieval-only test runner."""
    cases = tuple(case for case in dataset.cases if case.split in ("dev", "validation"))
    texts = [case.question for case in cases]
    local = embedding_profile.capabilities.local is True
    bound: Decimal | None
    if local or technique_id == "R03":
        bound = Decimal("0")
    else:
        try:
            bound = worst_case_embed_cost(embedding_profile, texts)
        except UnboundedCostError:
            bound = None

    blocked: str | None = None
    if not local and not paid_calls_on:
        blocked = "paid_calls_off"
    elif bound is None:
        blocked = "cost_unbounded"
    elif bound > 0 and monthly_cap_usd is not None and cap_spent_usd + bound > monthly_cap_usd:
        blocked = "monthly_cap_reached"
    elif not local:
        blocked = "test_runs_local_only"
    return TestRunEstimateView(
        dataset_id=dataset.dataset_id,
        dataset_version=dataset.dataset_version,
        index_version_id=index_version_id,
        technique_id=technique_id,
        n_questions=len(cases),
        embedding_profile_id=embedding_profile.id,
        local=local,
        total_max_usd=_money(bound),
        monthly_cap_usd=_money(monthly_cap_usd),
        blocked_reason=blocked,
    )


async def _fresh_estimate(
    scope,
    body: TestRunRequest | TestRunStart,
    request: Request,
    auth: Auth,
    uow: UowDep,
) -> tuple[Any, TestRunEstimateView]:
    store = _test_sets(request)
    try:
        dataset = store.get(scope, body.dataset_id)
    except KeyError:
        raise api_error(404, "test_set_not_found", "test set not found") from None
    factory = _require_uow(uow)
    try:
        async with factory(read_only=True) as unit:
            version = await unit.indexes.get_index_version(scope, body.index_version_id)
    except NotFoundError:
        raise api_error(404, "not_found", "not found") from None
    if version.state is not IndexState.READY:
        raise api_error(409, "not_ready", "index version is not ready")
    profile = _test_embedding_profile(request)
    if version.embedding_profile_id != profile.id:
        raise api_error(409, "embedding_profile_mismatch", "embedding profile does not match index")

    async with factory(read_only=True) as unit:
        projects = await unit.controls.project_values(scope)
        users = await unit.controls.user_values(scope, auth.actor_id)
        effective = resolve_controls(
            [StoredControl(c.control_id, c.value, c.locked) for c in projects],
            [StoredControl(c.control_id, c.value, c.locked) for c in users],
        )
        spent = Decimal("0")
    cap = await ControlsMonthlyCap(factory).monthly_cap(scope)
    search_by = effective.items["search_by"].value or "meaning"
    technique_id = {"meaning": "R02", "words": "R03", "both": "R06"}[str(search_by)]
    # Local profiles and the lexical technique have a zero cost bound: no cap check, no usage query.
    if cap is not None and profile.capabilities.local is not True and technique_id != "R03":
        now = datetime.now(UTC)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        async with factory(read_only=True) as unit:
            spent = await unit.run_usage.cap_spent(scope, since=month_start)
    estimate = estimate_test_run(
        dataset,
        index_version_id=body.index_version_id,
        technique_id=technique_id,
        embedding_profile=profile,
        paid_calls_on=bool(effective.items["paid_models"].value),
        monthly_cap_usd=cap,
        cap_spent_usd=spent,
    )
    return dataset, estimate


async def estimate_test_run_route(
    project_id: str,
    body: TestRunRequest,
    request: Request,
    auth: Auth,
    uow: UowDep,
) -> TestRunEstimateView:
    scope = _scope_or_404(auth, project_id)
    if "admin" not in auth.roles:
        raise api_error(403, "forbidden", "admin role required")
    _, estimate = await _fresh_estimate(scope, body, request, auth, uow)
    return estimate


async def start_test(
    project_id: str,
    body: TestRunStart,
    request: Request,
    auth: Auth,
    uow: UowDep,
    jobs: JobsDep,
    settings: SettingsDep,
) -> JobAccepted:
    scope = _scope_or_404(auth, project_id)
    if "admin" not in auth.roles:
        raise api_error(403, "forbidden", "admin role required")

    dataset, estimate = await _fresh_estimate(scope, body, request, auth, uow)
    if estimate.blocked_reason is not None:
        raise api_error(409, estimate.blocked_reason, "test run is blocked")

    confirmed = body.confirmed_total_max_usd
    fresh = estimate.total_max_usd
    if (confirmed is None) != (fresh is None) or (
        confirmed is not None and fresh is not None and Decimal(confirmed) != Decimal(fresh)
    ):
        raise api_error(409, "estimate_changed", "test run estimate changed")
    if settings.job_engine != "postgres":
        raise api_error(503, "engine_unavailable", "job engine is unavailable")
    if jobs is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")

    sha256 = dataset_sha256(dataset)
    try:
        # A repeated request gets the same job. The next sequence number is used only when the earlier job
        # failed or was cancelled; a test that succeeded is not run again.
        for sequence in itertools.count():
            record = await jobs.enqueue(
                JobSpec(
                    job_type=EXPERIMENT_RUN_JOB_TYPE,
                    scope=scope,
                    payload={
                        "dataset_id": dataset.dataset_id,
                        "dataset_version": dataset.dataset_version,
                        "dataset_sha256": sha256,
                        "index_version_id": body.index_version_id,
                        "technique_id": estimate.technique_id,
                        "technique_config": {},
                        "requested_by": auth.actor_id,
                    },
                    idempotency_key=experiment_run_idempotency_key(
                        sha256, body.index_version_id, estimate.technique_id, auth.actor_id, sequence
                    ),
                    run_at=datetime.now(UTC),
                    retry=RetryPolicy(),
                )
            )
            if record.status not in (JobStatus.FAILED, JobStatus.CANCELLED):
                break
    except JobError as exc:
        if exc.code in {"job_not_found", "scope_denied", "job_scope_mismatch"}:
            raise api_error(404, "not_found", "not found") from None
        if exc.code == "engine_unavailable":
            raise api_error(503, exc.code, "job engine is unavailable") from None
        if exc.code in {"job_store_unavailable", "database_url_missing"}:
            raise api_error(503, "storage_unavailable", "storage is unavailable") from None
        raise api_error(422, exc.code, "job request is invalid") from None
    return JobAccepted(job_id=record.job_id, status=record.status)


def register_accuracy_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/accuracy",
        get_accuracy,
        methods=["GET"],
        response_model=AccuracyOverviewView,
    )
    app.add_api_route(
        "/api/v1/projects/{project_id}/accuracy/test-sets",
        list_test_sets,
        methods=["GET"],
        response_model=list[TestSetView],
    )
    app.add_api_route(
        "/api/v1/projects/{project_id}/accuracy/tests:estimate",
        estimate_test_run_route,
        methods=["POST"],
        response_model=TestRunEstimateView,
    )
    app.add_api_route(
        "/api/v1/projects/{project_id}/accuracy/tests",
        start_test,
        methods=["POST"],
        status_code=202,
        response_model=JobAccepted,
    )
