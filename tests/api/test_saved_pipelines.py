import hashlib
import json
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.index_testing import InMemoryIndexRepository, make_new_index_version
from rag_foundry_domain.indexing import IndexState, IndexVersion
from rag_foundry_domain.pipeline_testing import InMemoryPipelineRepository
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
ARABIC = "خط معالجة عربي"


def _add_index(repo, scope) -> str:
    new = make_new_index_version((str(uuid.uuid4()),), dim=1024)
    version = IndexVersion(
        **new.model_dump(),
        id=str(uuid.uuid4()),
        tenant_id=scope.tenant_id,
        project_id=scope.project_id,
        state=IndexState.READY,
        chunk_count=3,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        ready_at=None,
    )
    repo._versions[version.id] = version
    return version.id


class Env:
    pass


@pytest.fixture
def env(request):
    env = Env()
    docs = InMemoryDocumentRepository((SCOPE, OTHER))
    views = InMemoryExtractionRepository(docs)
    env.indexes = InMemoryIndexRepository(views)
    env.pipelines = InMemoryPipelineRepository()
    env.uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=views, indexes=env.indexes, pipelines=env.pipelines)
    env.index_id = _add_index(env.indexes, SCOPE)
    env.other_index_id = _add_index(env.indexes, OTHER)
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id, OTHER.project_id), actor_id="actor-1"
    )
    app.dependency_overrides[get_uow] = lambda: env.uow
    env.app = app
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


def _url(scope=SCOPE, suffix=""):
    return f"/api/v1/projects/{scope.project_id}/pipelines{suffix}"


def _spec(index_id, retriever="R02", config=None):
    return {
        "schema_version": 1,
        "index_version_id": index_id,
        "retriever": {"technique_id": retriever, "config": config or {}},
        "selectors": [],
        "reranker": None,
    }


def _create(env, name="p1", spec=None, scope=SCOPE, **extra):
    body = {"name": name, "spec": spec or _spec(env.index_id), **extra}
    return env.client.post(_url(scope), json=body)


def _strip(body):
    body = dict(body)
    body["error"] = {k: v for k, v in body["error"].items() if k != "request_id"}
    return body


def test_create_get_update_revisions(env):
    created = _create(env, description="d")
    assert created.status_code == 201
    record = created.json()
    assert record["revision"] == 1
    assert record["created_by"] == "actor-1"
    assert record["updated_by"] == "actor-1"
    pid = record["id"]
    original_spec = record["spec"]

    new_spec = _spec(env.index_id, retriever="R01")
    updated = env.client.put(_url(suffix=f"/{pid}"), json={"name": "p1", "spec": new_spec, "expected_revision": 1})
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    assert updated.json()["spec"]["retriever"]["technique_id"] == "R01"

    latest = env.client.get(_url(suffix=f"/{pid}")).json()
    assert latest["revision"] == 2
    first = env.client.get(_url(suffix=f"/{pid}/revisions/1")).json()
    assert first["revision"] == 1
    assert first["spec"] == original_spec
    assert first["created_by"] == "actor-1"
    assert env.client.get(_url(suffix=f"/{pid}/revisions/3")).status_code == 404
    assert env.client.get(_url(suffix=f"/{pid}/revisions/0")).status_code == 404


def test_actor_comes_from_auth_not_body(env):
    response = _create(env, created_by="mallory")
    assert response.status_code == 422
    assert _create(env).json()["created_by"] == "actor-1"


def test_revision_conflict_and_name_taken(env):
    pid = _create(env, "one").json()["id"]
    _create(env, "two")
    stale = env.client.put(
        _url(suffix=f"/{pid}"), json={"name": "one", "spec": _spec(env.index_id), "expected_revision": 5}
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "revision_conflict"
    dup = _create(env, "two")
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "name_taken"
    rename = env.client.put(
        _url(suffix=f"/{pid}"), json={"name": "two", "spec": _spec(env.index_id), "expected_revision": 1}
    )
    assert rename.status_code == 409
    assert rename.json()["error"]["code"] == "name_taken"


def test_identical_404_for_unknown_nonuuid_other_project_and_deleted(env):
    other_pid = _create(env, "other", scope=OTHER, spec=_spec(env.other_index_id)).json()["id"]
    deleted_pid = _create(env, "gone").json()["id"]
    assert env.client.delete(_url(suffix=f"/{deleted_pid}")).status_code == 204
    ids = [str(uuid.uuid4()), "not-a-uuid", other_pid, deleted_pid]
    put_body = {"name": "x", "spec": _spec(env.index_id), "expected_revision": 1}
    bodies = []
    for pid in ids:
        responses = [
            env.client.get(_url(suffix=f"/{pid}")),
            env.client.get(_url(suffix=f"/{pid}/revisions/1")),
            env.client.put(_url(suffix=f"/{pid}"), json=put_body),
            env.client.delete(_url(suffix=f"/{pid}")),
        ]
        for response in responses:
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "not_found"
            bodies.append(_strip(response.json()))
    assert all(body == bodies[0] for body in bodies)


def test_other_project_index_version_is_404_and_nothing_stored(env):
    response = _create(env, spec=_spec(env.other_index_id))
    assert response.status_code == 404
    unknown = _create(env, spec=_spec(str(uuid.uuid4())))
    assert _strip(response.json()) == _strip(unknown.json())
    assert env.client.get(_url()).json() == []

    pid = _create(env, "ok").json()["id"]
    put = env.client.put(
        _url(suffix=f"/{pid}"),
        json={"name": "ok", "spec": _spec(env.other_index_id), "expected_revision": 1},
    )
    assert put.status_code == 404
    assert env.client.get(_url(suffix=f"/{pid}")).json()["revision"] == 1


def test_unknown_field_422_and_hash_matches_canonical_json(env):
    spec = _spec(env.index_id)
    bad = _create(env, spec={**spec, "extra": 1})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "validation_error"

    record = _create(env, spec=_spec(env.index_id, config={"b": 1, "a": ARABIC})).json()
    canonical = json.dumps(record["spec"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert record["spec_sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_oversize_spec_is_pipeline_too_large(env):
    response = _create(env, spec=_spec(env.index_id, config={"big": "x" * 20000}))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "pipeline_too_large"
    assert env.client.get(_url()).json() == []


def test_malformed_body_and_invalid_names(env):
    assert env.client.post(_url(), json={"name": "x"}).json()["error"]["code"] == "validation_error"
    for name in ("", "   ", "n" * 101):
        response = _create(env, name)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"
    long_description = _create(env, "d", description="d" * 501)
    assert long_description.status_code == 422


def test_list_scope_deleted_and_arabic(env):
    mine = _create(env, ARABIC, description=ARABIC).json()
    gone = _create(env, "gone").json()
    _create(env, "elsewhere", scope=OTHER, spec=_spec(env.other_index_id))
    env.client.delete(_url(suffix=f"/{gone['id']}"))
    rows = env.client.get(_url()).json()
    assert [r["id"] for r in rows] == [mine["id"]]
    assert rows[0]["name"] == ARABIC
    assert rows[0]["description"] == ARABIC
    assert rows[0]["updated_by"] == "actor-1"
    assert set(rows[0]) == {"id", "name", "description", "revision", "created_by", "updated_by", "updated_at"}
    assert env.client.get(_url(suffix=f"/{mine['id']}")).json()["name"] == ARABIC
    # a deleted pipeline frees its name
    assert _create(env, "gone").status_code == 201


def test_list_pagination_validation(env):
    for bad in ("offset=-1", "limit=0", "limit=101"):
        assert env.client.get(_url() + "?" + bad).status_code == 422
    for i in range(3):
        _create(env, f"n{i}")
    assert len(env.client.get(_url() + "?limit=2").json()) == 2
    assert len(env.client.get(_url() + "?offset=2&limit=2").json()) == 1


def test_out_of_scope_project_is_404(env):
    stranger = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
    assert env.client.get(_url(stranger)).status_code == 404
    assert _create(env, scope=stranger).status_code == 404


def test_corrupt_stored_spec_is_500_not_404(env):
    pid = _create(env).json()["id"]
    record = env.pipelines._records[pid]
    row = record.revisions[-1]
    record.revisions[-1] = type(row)(**{**row.__dict__, "spec_json": '{"tag":"a"}'})
    response = env.client.get(_url(suffix=f"/{pid}"))
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "pipeline_corrupt"
    assert env.client.get(_url(suffix=f"/{pid}/revisions/1")).json()["error"]["code"] == "pipeline_corrupt"


def test_no_database_is_503(env):
    env.app.dependency_overrides[get_uow] = lambda: None
    pid = str(uuid.uuid4())
    body = {"name": "x", "spec": _spec(env.index_id), "expected_revision": 1}
    responses = [
        env.client.get(_url()),
        env.client.post(_url(), json={"name": "x", "spec": _spec(env.index_id)}),
        env.client.get(_url(suffix=f"/{pid}")),
        env.client.get(_url(suffix=f"/{pid}/revisions/1")),
        env.client.put(_url(suffix=f"/{pid}"), json=body),
        env.client.delete(_url(suffix=f"/{pid}")),
    ]
    for response in responses:
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "storage_unavailable"


def test_nul_in_name_is_422_and_nothing_stored(env):
    response = _create(env, "bad\u0000name")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert env.client.get(_url()).json() == []
