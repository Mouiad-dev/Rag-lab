import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_job_queue, get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.index_testing import InMemoryIndexRepository
from rag_foundry_domain.indexing import IndexState, IndexVersion
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_jobs.index_build import INDEX_BUILD_JOB_TYPE, index_build_idempotency_key
from rag_foundry_jobs.models import JobRecord, JobStatus

TENANT = str(uuid.uuid4())
SCOPE = Scope(tenant_id=TENANT, project_id=str(uuid.uuid4()))
OTHER_PROJECT = Scope(tenant_id=TENANT, project_id=str(uuid.uuid4()))
OTHER_TENANT = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
NOW = datetime(2026, 12, 16, tzinfo=UTC)
HASH = "a" * 64


class FakeJobs:
    def __init__(self):
        self.specs = []
        self._ids = {}

    async def enqueue(self, spec):
        self.specs.append(spec)
        job_id = self._ids.setdefault((spec.scope, spec.idempotency_key), str(uuid.uuid4()))
        return JobRecord(
            job_id=job_id,
            run_id=job_id,
            status=JobStatus.QUEUED,
            attempt=0,
            scope=spec.scope,
            created_at=NOW,
            updated_at=NOW,
            run_at=spec.run_at,
        )


def _version(scope, state=IndexState.READY):
    return IndexVersion(
        chunker_id="C05",
        chunker_version="1.0.0",
        chunker_config_json="{}",
        chunker_config_sha256="44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
        embedding_profile_id="p",
        embedding_provider="ollama",
        embedding_model="m",
        embedding_dim=4,
        distance="cosine",
        embedding_key=HASH,
        extraction_view_ids=(str(uuid.uuid4()),),
        corpus_sha256=HASH,
        unanchored_chunk_count=0,
        id=str(uuid.uuid4()),
        tenant_id=scope.tenant_id,
        project_id=scope.project_id,
        state=state,
        chunk_count=1,
        created_at=NOW,
        ready_at=NOW if state is IndexState.READY else None,
    )


class Env:
    pass


def _env(request, *, roles=("admin",), engine="postgres"):
    env = Env()
    docs = InMemoryDocumentRepository((SCOPE, OTHER_PROJECT, OTHER_TENANT))
    views = InMemoryExtractionRepository(docs)
    env.indexes = InMemoryIndexRepository(views)
    env.uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=views, indexes=env.indexes)
    env.jobs = FakeJobs()
    env.ready = _version(SCOPE)
    env.building = _version(SCOPE, IndexState.BUILDING)
    env.foreign_project = _version(OTHER_PROJECT)
    env.foreign_tenant = _version(OTHER_TENANT)
    for row in (env.ready, env.building, env.foreign_project, env.foreign_tenant):
        env.indexes._versions[row.id] = row
    app = create_app(Settings(environment="test", job_engine=engine))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=TENANT, project_ids=(SCOPE.project_id,), actor_id="admin-1", roles=frozenset(roles)
    )
    app.dependency_overrides[get_uow] = lambda: env.uow
    app.dependency_overrides[get_job_queue] = lambda: env.jobs
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


def _url(version_id, project=SCOPE.project_id):
    return f"/api/v1/projects/{project}/index-versions/{version_id}:rebuild"


async def _set(env, control_id, value):
    async with env.uow() as unit:
        await unit.controls.set_project(SCOPE, control_id, value, locked=False, actor="admin-1", now=NOW)
        await unit.commit()


def test_admin_rebuild_uses_project_control_values(request):
    env = _env(request)
    env.client.portal.call(_set, env, "piece_size", "400")
    env.client.portal.call(_set, env, "piece_overlap", "60")
    response = env.client.post(_url(env.ready.id))
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    (spec,) = env.jobs.specs
    assert spec.job_type == INDEX_BUILD_JOB_TYPE
    assert spec.scope == SCOPE
    assert spec.payload == {"source_index_version_id": env.ready.id, "chunk_size": 400, "chunk_overlap": 60}
    assert spec.idempotency_key == index_build_idempotency_key(env.ready.id, 400, 60)
    assert env.indexes._versions[env.ready.id] == env.ready


def test_rebuild_without_controls_uses_runtime_indexing_values(request):
    env = _env(request)
    response = env.client.post(_url(env.ready.id))
    assert response.status_code == 202, response.text
    (spec,) = env.jobs.specs
    assert spec.payload["chunk_size"] == 800
    assert spec.payload["chunk_overlap"] == 100


def test_member_cannot_rebuild(request):
    env = _env(request, roles=("member",))
    response = env.client.post(_url(env.ready.id))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert env.jobs.specs == []


def test_out_of_scope_project_and_tenant_are_404_and_nothing_enqueued(request):
    env = _env(request)
    codes = [
        env.client.post(_url(env.ready.id, OTHER_PROJECT.project_id)),
        env.client.post(_url(env.foreign_project.id)),
        env.client.post(_url(env.foreign_tenant.id)),
        env.client.post(_url(str(uuid.uuid4()))),
    ]
    assert [r.status_code for r in codes] == [404, 404, 404, 404]
    assert env.jobs.specs == []


def test_not_ready_version_is_409(request):
    env = _env(request)
    response = env.client.post(_url(env.building.id))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_ready"
    assert env.jobs.specs == []


def test_same_values_give_same_idempotency_key_and_job(request):
    env = _env(request)
    first = env.client.post(_url(env.ready.id))
    second = env.client.post(_url(env.ready.id))
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert env.jobs.specs[0].idempotency_key == env.jobs.specs[1].idempotency_key


def test_job_engine_off_is_503(request):
    env = _env(request, engine="temporal")
    response = env.client.post(_url(env.ready.id))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "engine_unavailable"
    assert env.jobs.specs == []


def test_overlap_too_large_is_422(request):
    env = _env(request)
    env.client.portal.call(_set, env, "piece_size", "200")
    env.client.portal.call(_set, env, "piece_overlap", "120")
    response = env.client.post(_url(env.ready.id))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "overlap_too_large"
    assert env.jobs.specs == []


def test_rebuild_path_does_not_clash_with_list_route(request):
    env = _env(request)
    listed = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/index-versions")
    assert listed.status_code == 200
    assert isinstance(listed.json(), list)
    assert env.client.get(_url(env.ready.id)).status_code == 405


@pytest.mark.parametrize("bad", ["not-a-version"])
def test_unknown_version_text_is_404(request, bad):
    env = _env(request)
    assert env.client.post(_url(bad)).status_code == 404
