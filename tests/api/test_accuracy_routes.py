import asyncio
import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.accuracy import summarize_record
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.experiment_testing import BASE_TIME, InMemoryExperimentRunRepository, make_new_experiment_run
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
OUTSIDE = str(uuid.uuid4())


def _summary(split="validation", group="all", *, hit=0.75, recall=0.6, ndcg=0.7, mrr=0.55, n=4):
    return {
        "split": split,
        "group": group,
        "n_cases": n,
        "n_answerable": n - 1,
        "n_errors": 1,
        "hit_rate": {"1": 0.25, "3": 0.5, "5": hit},
        "recall": {"1": 0.2, "3": 0.4, "5": recall},
        "ndcg": {"1": 0.3, "3": 0.45, "5": ndcg},
        "mrr": mrr,
    }


def _result(*, ks=(1, 3, 5), labels=("alpha",), cases=None, summaries=None):
    return {
        "format": "rag-foundry.eval-run-results",
        "format_version": "1",
        "config": {
            "ks": list(ks),
            "techniques": [{"label": label, "technique_id": f"R0{i + 2}"} for i, label in enumerate(labels)],
        },
        "summaries": summaries if summaries is not None else {label: [_summary()] for label in labels},
        "cases": cases or [],
    }


class Env:
    pass


def _build(request):
    env = Env()
    env.repo = InMemoryExperimentRunRepository()
    env.uow = InMemoryUnitOfWorkFactory(experiments=env.repo)
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id, OTHER.project_id), actor_id="accuracy-actor"
    )
    app.dependency_overrides[get_uow] = lambda: env.uow
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


@pytest.fixture
def env(request):
    return _build(request)


def _url(scope=SCOPE):
    return f"/api/v1/projects/{scope.project_id}/accuracy"


def _record(env, tag, *, hours=0, scope=SCOPE, dataset="dataset-1", result=None, labels=("alpha",)):
    raw = json.dumps(result if result is not None else _result(labels=labels), sort_keys=True)
    new = make_new_experiment_run(tag, results_json=raw).model_copy(update={"dataset_id": dataset})
    return asyncio.run(env.repo.record(scope, new, BASE_TIME + timedelta(hours=hours)))


def test_empty_overview_is_null_and_empty(env):
    response = env.client.get(_url())
    assert response.status_code == 200
    assert response.json()["latest"] is None and response.json()["trend"] == []
    assert response.json()["unreadable"] == 0


def test_summarizes_metrics_and_review_verdicts(env):
    cases = [
        {
            "split": "validation",
            "case_id": "late",
            "label": "alpha",
            "status": "ok",
            "metrics": {"answerable": True, "first_relevant_rank": 2},
        },
        {
            "split": "validation",
            "case_id": "error",
            "label": "beta",
            "status": "error",
            "metrics": {"answerable": True, "first_relevant_rank": None},
        },
        {
            "split": "validation",
            "case_id": "miss",
            "label": "alpha",
            "status": "ok",
            "metrics": {"answerable": True, "first_relevant_rank": None},
        },
    ]
    summaries = {
        "alpha": [
            _summary("dev", "all", hit=0.11, recall=0.12, ndcg=0.13, mrr=0.14, n=40),
            _summary("validation", "arabic", hit=0.21, recall=0.22, ndcg=0.23, mrr=0.24, n=5),
            _summary("validation", "all", hit=0.75, recall=0.6, ndcg=0.7, mrr=0.55, n=4),
        ],
        "beta": [
            _summary("dev", "all", hit=0.31, recall=0.32, ndcg=0.33, mrr=0.34, n=40),
            _summary("validation", "english", hit=0.41, recall=0.42, ndcg=0.43, mrr=0.44, n=5),
            _summary("validation", "all", hit=0.85, recall=0.65, ndcg=0.72, mrr=0.5, n=6),
        ],
    }
    result = _result(labels=("alpha", "beta"), cases=cases, summaries=summaries)
    row = _record(env, "metrics", result=result, labels=("alpha", "beta"))
    body = env.client.get(_url()).json()["latest"]
    assert body["split"] == "validation"
    assert [
        (t["label"], t["technique_id"], t["n_cases"], t["hit_rate_at_5"], t["recall_at_5"], t["ndcg_at_5"], t["mrr"])
        for t in body["techniques"]
    ] == [("alpha", "R02", 4, 0.75, 0.6, 0.7, 0.55), ("beta", "R03", 6, 0.85, 0.65, 0.72, 0.5)]
    assert body["experiment_id"] == row.id
    assert all(
        body[field] is None
        for field in ("faithfulness", "citation_accuracy", "abstention_correctness", "ttft_ms", "end_to_end_ms")
    )
    assert [(item["verdict"], item["case_id"]) for item in body["review"]] == [
        ("error", "error"),
        ("not_found", "miss"),
        ("found_late", "late"),
    ]


def test_missing_k_values_do_not_hide_mrr():
    view = summarize_record(_result(ks=(1, 3)))
    assert view["techniques"][0].hit_rate_at_5 is None
    assert view["techniques"][0].recall_at_5 is None
    assert view["techniques"][0].ndcg_at_5 is None
    assert view["techniques"][0].mrr == 0.55


def test_dataset_filter_and_eight_oldest_first_trend(env):
    rows = [_record(env, f"trend-{i}", hours=i + 1, labels=(f"tech-{i}",)) for i in range(9)]
    skipped = _record(env, "skip", hours=20, dataset="other-dataset")
    unfiltered = env.client.get(_url()).json()
    assert unfiltered["latest"]["experiment_id"] == skipped.id
    assert skipped.id in [point["experiment_id"] for point in unfiltered["trend"]]
    filtered = env.client.get(_url(), params={"dataset_id": "dataset-1"}).json()
    assert filtered["latest"]["experiment_id"] == rows[-1].id
    assert len(filtered["trend"]) == 8
    assert [point["experiment_id"] for point in filtered["trend"]] == [row.id for row in rows[-8:]]
    assert [point["technique_label"] for point in filtered["trend"]] == [f"tech-{i}" for i in range(1, 9)]
    assert skipped.id not in [point["experiment_id"] for point in filtered["trend"]]


def test_corrupt_and_unknown_records_count_as_unreadable(env):
    corrupt = make_new_experiment_run("corrupt", results_json="not json")
    asyncio.run(env.repo.record(SCOPE, corrupt, BASE_TIME))
    unknown = _result()
    unknown["format"] = "elsewhere"
    _record(env, "unknown", hours=2, result=unknown)
    response = env.client.get(_url())
    assert response.status_code == 200
    assert response.json()["unreadable"] == 2


def test_non_object_results_are_skipped_without_error(env):
    _record(env, "list", hours=1, result=[])
    good = _record(env, "good", hours=0)
    response = env.client.get(_url())
    assert response.status_code == 200
    body = response.json()
    assert body["unreadable"] == 1
    assert body["latest"]["experiment_id"] == good.id
    assert summarize_record([]) is None
    assert summarize_record({**_result(), "summaries": []}) is None


def test_review_rows_capped_at_twenty_in_sorted_order(env):
    cases = [
        {
            "split": "validation",
            "case_id": f"case-{i:02d}",
            "label": "alpha",
            "status": "error",
            "metrics": {"answerable": True, "first_relevant_rank": None},
        }
        for i in reversed(range(25))
    ]
    _record(env, "many-errors", result=_result(cases=cases))
    review = env.client.get(_url()).json()["latest"]["review"]
    assert len(review) == 20
    assert [item["case_id"] for item in review] == [f"case-{i:02d}" for i in range(20)]


def test_cross_project_and_out_of_scope_isolation(env):
    foreign = Scope(tenant_id=SCOPE.tenant_id, project_id=OUTSIDE)
    row = _record(env, "other-project", scope=foreign)
    sibling = _record(env, "sibling-project", scope=OTHER)
    own = env.client.get(_url()).json()
    assert own["latest"] is None and own["trend"] == [] and own["unreadable"] == 0
    assert row.id not in [point["experiment_id"] for point in own["trend"]]
    assert sibling.id not in [point["experiment_id"] for point in own["trend"]]
    assert env.client.get(_url(OTHER)).json()["latest"]["experiment_id"] == sibling.id
    denied = env.client.get(f"/api/v1/projects/{OUTSIDE}/accuracy")
    assert denied.status_code == 404
