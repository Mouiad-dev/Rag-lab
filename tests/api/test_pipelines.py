import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_full_text_available, get_reranker_available, get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.index_testing import InMemoryIndexRepository, make_new_index_version
from rag_foundry_domain.indexing import IndexState, IndexVersion, embedding_key_for
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_providers.adapters.ollama import ollama_embedding_profile

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
PROFILE = ollama_embedding_profile()


class NoChunkReads(InMemoryIndexRepository):
    """Validation must not read chunks or vectors."""

    async def list_chunks(self, *a, **k):
        raise AssertionError("list_chunks called")

    async def search(self, *a, **k):
        raise AssertionError("search called")

    async def chunk_embeddings(self, *a, **k):
        raise AssertionError("chunk_embeddings called")

    async def fts_search(self, *a, **k):
        raise AssertionError("fts_search called")

    async def sparse_search(self, *a, **k):
        raise AssertionError("sparse_search called")

    async def representation_search(self, *a, **k):
        raise AssertionError("representation_search called")


def _add(repo, scope, *, chunk_count=10, state=IndexState.READY, offset=0, model="bge-m3") -> IndexVersion:
    new = make_new_index_version((str(uuid.uuid4()),), dim=1024).model_copy(
        update={
            "embedding_provider": PROFILE.provider,
            "embedding_model": model,
            "embedding_key": embedding_key_for(PROFILE.provider, model, 1024),
        }
    )
    version = IndexVersion(
        **new.model_dump(),
        id=str(uuid.uuid4()),
        tenant_id=scope.tenant_id,
        project_id=scope.project_id,
        state=state,
        chunk_count=chunk_count,
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=offset),
        ready_at=None,
    )
    repo._versions[version.id] = version
    return version


class Env:
    pass


@pytest.fixture
def env(request):
    env = Env()
    docs = InMemoryDocumentRepository((SCOPE, OTHER))
    views = InMemoryExtractionRepository(docs)
    env.repo = NoChunkReads(views)
    env.uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=views, indexes=env.repo)
    env.full_text = True
    env.reranker = True
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id, OTHER.project_id), actor_id="test"
    )
    app.dependency_overrides[get_uow] = lambda: env.uow
    app.dependency_overrides[get_full_text_available] = lambda: env.full_text
    app.dependency_overrides[get_reranker_available] = lambda: env.reranker
    env.app = app
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


def _url(scope=SCOPE, path="index-versions"):
    return f"/api/v1/projects/{scope.project_id}/{path}"


def _body(version_id, retriever="R02", selectors=(), reranker=None, retriever_config=None):
    return {
        "schema_version": 1,
        "index_version_id": version_id,
        "retriever": {"technique_id": retriever, "config": retriever_config or {}},
        "selectors": [{"technique_id": s, "config": {}} for s in selectors],
        "reranker": {"technique_id": reranker, "config": {}} if reranker else None,
    }


def _validate(env, body, scope=SCOPE):
    return env.client.post(_url(scope, "pipelines:validate"), json=body)


def _strip(body):
    body = dict(body)
    body["error"] = {k: v for k, v in body["error"].items() if k != "request_id"}
    return body


def test_list_shape_and_order(env):
    first = _add(env.repo, SCOPE, offset=0)
    second = _add(env.repo, SCOPE, offset=1, state=IndexState.BUILDING)
    response = env.client.get(_url())
    assert response.status_code == 200
    rows = response.json()
    assert [r["id"] for r in rows] == [second.id, first.id]
    assert set(rows[0]) == {
        "id", "state", "chunk_count", "created_at", "ready_at", "chunker_id", "chunker_version",
        "embedding_provider", "embedding_model", "embedding_dim", "embedding_key", "extraction_view_count",
    }  # fmt: skip
    assert rows[0]["state"] == "building" and rows[0]["extraction_view_count"] == 1
    assert rows[0]["embedding_key"] == second.embedding_key


def test_list_shows_only_in_scope_versions(env):
    own = _add(env.repo, SCOPE)
    foreign = _add(env.repo, OTHER)
    assert [r["id"] for r in env.client.get(_url()).json()] == [own.id]
    assert [r["id"] for r in env.client.get(_url(OTHER)).json()] == [foreign.id]


def test_list_paging_and_bad_page(env):
    for i in range(3):
        _add(env.repo, SCOPE, offset=i)
    assert len(env.client.get(_url() + "?limit=2").json()) == 2
    assert len(env.client.get(_url() + "?offset=2&limit=2").json()) == 1
    for query in ("?limit=0", "?limit=101", "?offset=-1"):
        response = env.client.get(_url() + query)
        assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


def test_list_unauthorized_project_is_hidden(env):
    response = env.client.get(f"/api/v1/projects/{uuid.uuid4()}/index-versions")
    assert response.status_code == 404


def test_validate_valid(env):
    version = _add(env.repo, SCOPE)
    response = _validate(env, _body(version.id, selectors=["R10"]))
    assert response.status_code == 200
    assert response.json() == {"valid": True, "issues": []}


def test_validate_returns_all_problems(env):
    version = _add(env.repo, SCOPE, model="other-model")
    env.reranker = False
    response = _validate(env, _body(version.id, selectors=["R10", "R10"], reranker="R19"))
    assert response.status_code == 200
    data = response.json()
    assert data["valid"] is False
    assert sorted(i["code"] for i in data["issues"]) == [
        "duplicate_selector",
        "incompatible_embedding",
        "reranker_unavailable",
    ]
    assert {"code", "stage", "technique_id", "fields"} == set(data["issues"][0])


def test_validate_fts_and_corpus_size(env):
    version = _add(env.repo, SCOPE, chunk_count=20001)
    env.full_text = False
    assert [i["code"] for i in _validate(env, _body(version.id, "R04")).json()["issues"]] == ["fts_unavailable"]
    codes = [i["code"] for i in _validate(env, _body(version.id, "R06")).json()["issues"]]
    assert codes == ["lexical_corpus_too_large"]
    config = {"max_chunks": 10}
    codes = [i["code"] for i in _validate(env, _body(version.id, "R03", retriever_config=config)).json()["issues"]]
    assert codes == ["lexical_corpus_too_large"]


def test_validate_not_ready(env):
    version = _add(env.repo, SCOPE, state=IndexState.BUILDING)
    codes = [i["code"] for i in _validate(env, _body(version.id, "R03")).json()["issues"]]
    assert codes == ["index_not_ready"]


def test_validate_unknown_and_other_project_are_identical_404(env):
    foreign = _add(env.repo, OTHER)
    unknown = _validate(env, _body(str(uuid.uuid4())))
    other = _validate(env, _body(foreign.id))
    assert unknown.status_code == other.status_code == 404
    assert _strip(unknown.json()) == _strip(other.json())
    assert unknown.json()["error"]["code"] == "not_found"


def test_validate_malformed_body_is_422(env):
    response = _validate(env, {"schema_version": 1})
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"
    bad = _body(str(uuid.uuid4()).upper())
    assert _validate(env, bad).status_code == 422


def test_validate_reads_no_chunks_and_calls_no_provider(env, monkeypatch):
    # NoChunkReads raises on any chunk/vector read; the embedding profile is metadata only.
    calls = []
    monkeypatch.setattr(
        "rag_foundry_providers.adapters.ollama.OllamaEmbeddingModel.embed",
        lambda *a, **k: calls.append(1),
    )
    version = _add(env.repo, SCOPE)
    assert _validate(env, _body(version.id, selectors=["R09"], reranker="R19")).status_code == 200
    assert calls == []


def test_no_database_gives_503():
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id,), actor_id="test"
    )
    with TestClient(app) as client:
        listing = client.get(_url())
        validate = client.post(_url(path="pipelines:validate"), json=_body(str(uuid.uuid4())))
    for response in (listing, validate):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "storage_unavailable"


def test_registry_unavailable_gives_503(env):
    from rag_foundry_api.deps import get_indexing

    env.app.dependency_overrides[get_indexing] = lambda: None
    version = _add(env.repo, SCOPE)
    response = _validate(env, _body(version.id))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "technique_registry_unavailable"


def test_invalid_config_response_does_not_echo_keys(env):
    version = _add(env.repo, SCOPE)
    body = _body(version.id, retriever_config={"k": 1, "secret_value_xyz": {"nested_secret_abc": 1}})
    response = _validate(env, body)
    assert response.status_code == 200
    assert "secret_value_xyz" not in response.text and "nested_secret_abc" not in response.text
    assert response.json()["issues"][0]["fields"] == ["unknown_field"]


def test_oversize_spec_on_validate_is_pipeline_too_large(env):
    version = _add(env.repo, SCOPE)
    response = _validate(env, _body(version.id, retriever_config={"big": "x" * 20000}))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "pipeline_too_large"
