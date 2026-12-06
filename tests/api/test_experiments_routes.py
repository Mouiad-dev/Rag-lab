import asyncio
import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.experiment_testing import BASE_TIME, InMemoryExperimentRunRepository, make_new_experiment_run
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))


class Env:
    pass


def _build(request, with_db=True):
    env = Env()
    env.repo = InMemoryExperimentRunRepository()
    env.uow = InMemoryUnitOfWorkFactory(experiments=env.repo)
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id, OTHER.project_id), actor_id="actor-1"
    )
    app.dependency_overrides[get_uow] = (lambda: env.uow) if with_db else (lambda: None)
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


@pytest.fixture
def env(request):
    return _build(request)


@pytest.fixture
def nodb(request):
    return _build(request, with_db=False)


def _url(scope=SCOPE, suffix=""):
    return f"/api/v1/projects/{scope.project_id}/experiments{suffix}"


def _record(env, tag, hours=0, scope=SCOPE, results_json=None):
    new = make_new_experiment_run(tag, results_json=results_json)
    return asyncio.run(env.repo.record(scope, new, BASE_TIME + timedelta(hours=hours)))


def test_empty_store(env):
    response = env.client.get(_url())
    assert response.status_code == 200
    assert response.json() == {"items": [], "next_before": None, "next_before_id": None}


def test_paging_newest_first_no_duplicates(env):
    rows = [_record(env, tag, hours) for hours, tag in enumerate("abc")]
    first = env.client.get(_url(), params={"limit": 2}).json()
    assert [i["id"] for i in first["items"]] == [rows[2].id, rows[1].id]
    assert first["next_before_id"] == rows[1].id
    second = env.client.get(
        _url(), params={"limit": 2, "before": first["next_before"], "before_id": first["next_before_id"]}
    ).json()
    assert [i["id"] for i in second["items"]] == [rows[0].id]
    assert second["next_before"] is None and second["next_before_id"] is None


def test_detail_results_parsed_and_list_has_none(env):
    row = _record(env, "a", results_json='{"k": [1, 2, {"x": null}], "t": "ع"}')
    detail = env.client.get(_url(suffix=f"/{row.id}"))
    assert detail.status_code == 200
    assert detail.json()["results"] == json.loads(row.results_json)
    assert detail.json()["id"] == row.id
    listed = env.client.get(_url()).json()["items"][0]
    assert "results" not in listed and listed["results_sha256"] == row.results_sha256


def test_other_project_isolated(env):
    row = _record(env, "a")
    assert env.client.get(_url(OTHER)).json()["items"] == []
    hidden = env.client.get(_url(OTHER, f"/{row.id}"))
    unknown = env.client.get(_url(OTHER, f"/{uuid.uuid4()}"))
    malformed = env.client.get(_url(suffix="/not-a-uuid"))
    assert hidden.status_code == unknown.status_code == malformed.status_code == 404

    def body(r):
        error = dict(r.json()["error"])
        error.pop("request_id")
        return error

    assert body(hidden) == body(unknown) == body(malformed)


def test_invalid_query_and_no_database(env, nodb):
    assert env.client.get(_url(), params={"before": "2026-01-01T00:00:00Z"}).status_code == 422
    lone = env.client.get(_url(), params={"before_id": str(uuid.uuid4())})
    assert lone.status_code == 422 and lone.json()["error"]["code"] == "invalid_cursor"
    assert env.client.get(_url(), params={"limit": 101}).status_code == 422
    naive = env.client.get(_url(), params={"before": "2026-01-01T00:00:00", "before_id": str(uuid.uuid4())})
    assert naive.status_code == 422 and naive.json()["error"]["code"] == "invalid_cursor"
    bad_id = env.client.get(_url(), params={"before": "2026-01-01T00:00:00Z", "before_id": "not-a-uuid"})
    assert bad_id.status_code == 422 and bad_id.json()["error"]["code"] == "invalid_cursor"
    unavailable = nodb.client.get(_url())
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "storage_unavailable"


def test_corrupt_results_is_500(env):
    row = _record(env, "a", results_json="{not json")
    response = env.client.get(_url(suffix=f"/{row.id}"))
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "experiment_record_corrupt"
    assert "not json" not in response.text


def test_write_methods_not_allowed(env):
    row = _record(env, "a")
    for path in (_url(), _url(suffix=f"/{row.id}")):
        for method in ("post", "put", "delete"):
            assert getattr(env.client, method)(path).status_code == 405
