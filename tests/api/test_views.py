import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_extraction_service, get_intake_service, get_job_queue
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_ingestion import IntakeService
from rag_foundry_ingestion.extract import ExtractionLimits
from rag_foundry_ingestion.extraction import ExtractionService
from rag_foundry_jobs.extraction import EXTRACTION_JOB_TYPE
from rag_foundry_jobs.models import JobStatus
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_storage import LocalObjectStore
from rag_foundry_worker.extraction_job import ExtractionJobHandler, build_extraction_service
from rag_foundry_worker.jobs.memory import InMemoryJobEngine

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER_SCOPE = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
NOW = datetime(2026, 12, 4, tzinfo=UTC)


class Stream:
    def __init__(self, data):
        self.data = data

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        yield self.data


class AllowScope:
    async def check(self, scope):
        return None


class Env:
    pass


def _setup(tmp_path, request, *, temporal=False, no_extractors=False):
    env = Env()
    store = LocalObjectStore(tmp_path)
    docs = InMemoryDocumentRepository((SCOPE, OTHER_SCOPE))
    env.views = InMemoryExtractionRepository(docs)
    uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=env.views)
    env.intake = IntakeService(store, uow, max_bytes=100_000)
    if no_extractors:
        env.extraction = ExtractionService(store, uow, extractors={}, limits=ExtractionLimits())

        def service_factory():
            return env.extraction
    else:
        env.extraction = build_extraction_service(store, uow)

        def service_factory():
            return build_extraction_service(store, uow)

    registry = JobRegistry()
    registry.register(EXTRACTION_JOB_TYPE, ExtractionJobHandler(service_factory))
    env.engine = InMemoryJobEngine(registry, AllowScope(), lambda: datetime.now(UTC))
    settings = Settings(environment="test", job_engine="temporal" if temporal else "postgres")
    app = create_app(settings)
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id, OTHER_SCOPE.project_id), actor_id="test"
    )
    app.dependency_overrides[get_intake_service] = lambda: env.intake
    app.dependency_overrides[get_extraction_service] = lambda: env.extraction
    app.dependency_overrides[get_job_queue] = lambda: env.engine
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


ARABIC_TEXT = "\u0645\u0631\u062d\u0628\u0627 \u0628\u0627\u0644\u0639\u0627\u0644\u0645\n".encode()


def _ingest(
    env,
    scope=SCOPE,
    data=ARABIC_TEXT,
    media="text/plain",
):
    response = env.client.post(
        f"/api/v1/projects/{scope.project_id}/documents",
        files={"file": ("a.txt", data, media)},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["document_id"], response.json()["version_id"]


async def _wait_for(env, job_id, scope=SCOPE):
    for _ in range(200):
        record = await env.engine.get(job_id, scope)
        if record.status in {JobStatus.SUCCEEDED, JobStatus.FAILED}:
            return record
        await asyncio.sleep(0.005)
    raise AssertionError("extraction job did not finish")


def _drive(env, job_id, scope=SCOPE):
    async def run():
        stop = asyncio.Event()
        worker = asyncio.create_task(env.engine.run_worker(stop))
        try:
            return await _wait_for(env, job_id, scope)
        finally:
            stop.set()
            await worker

    return env.client.portal.call(run)


def test_enqueue_worker_and_arabic_views(tmp_path, request):
    env = _setup(tmp_path, request)
    doc_id, version_id = _ingest(env)
    path = f"/api/v1/projects/{SCOPE.project_id}/documents/{doc_id}/versions/{version_id}/extractions"
    accepted = env.client.post(path)
    assert accepted.status_code == 202
    job_id = accepted.json()["job_id"]
    assert _drive(env, job_id).status is JobStatus.SUCCEEDED
    assert env.client.get(f"/api/v1/projects/{SCOPE.project_id}/jobs/{job_id}").json()["status"] == "succeeded"
    listed = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/versions/{version_id}/views")
    assert listed.status_code == 200 and len(listed.json()) == 1
    detail = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/views/{listed.json()[0]['id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["canonical_text"].startswith("\u0645\u0631\u062d\u0628\u0627")
    for block in body["blocks"]:
        assert body["canonical_text"][block["start"] : block["end"]]


def test_repeated_post_returns_same_job(tmp_path, request):
    env = _setup(tmp_path, request)
    doc_id, version_id = _ingest(env)
    path = f"/api/v1/projects/{SCOPE.project_id}/documents/{doc_id}/versions/{version_id}/extractions"
    first, second = env.client.post(path), env.client.post(path)
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]


def test_unsupported_media_job_fails(tmp_path, request):
    env = _setup(tmp_path, request, no_extractors=True)
    doc_id, version_id = _ingest(env)
    path = f"/api/v1/projects/{SCOPE.project_id}/documents/{doc_id}/versions/{version_id}/extractions"
    job_id = env.client.post(path).json()["job_id"]
    record = _drive(env, job_id)
    assert record.status is JobStatus.FAILED
    assert record.last_error_code == "unsupported_extractor"


@pytest.mark.parametrize("route", ["jobs", "views", "versions"])
def test_other_project_resource_is_same_404_as_unknown(tmp_path, request, route):
    env = _setup(tmp_path, request)
    doc_id, version_id = _ingest(env, OTHER_SCOPE)
    job_id = None
    view_id = None
    if route in {"jobs", "views"}:
        enqueue_url = f"/api/v1/projects/{OTHER_SCOPE.project_id}/documents/{doc_id}/versions/{version_id}/extractions"
        queued = env.client.post(enqueue_url)
        assert queued.status_code == 202
        job_id = queued.json()["job_id"]
        assert _drive(env, job_id, OTHER_SCOPE).status is JobStatus.SUCCEEDED
        view_id = env.views._views[0].id
    if route == "jobs":
        path = f"/api/v1/projects/{SCOPE.project_id}/jobs/{uuid.uuid4()}"
        other_path = f"/api/v1/projects/{SCOPE.project_id}/jobs/{job_id}"
    elif route == "views":
        path = f"/api/v1/projects/{SCOPE.project_id}/views/{uuid.uuid4()}"
        other_path = f"/api/v1/projects/{SCOPE.project_id}/views/{view_id}"
    else:
        path = f"/api/v1/projects/{SCOPE.project_id}/versions/{uuid.uuid4()}/views"
        other_path = f"/api/v1/projects/{SCOPE.project_id}/versions/{version_id}/views"
    left, right = env.client.get(path).json(), env.client.get(other_path).json()
    assert left["error"]["code"] == right["error"]["code"] == "not_found"
    assert {**left["error"], "request_id": None} == {**right["error"], "request_id": None}
    assert left["error"]["request_id"] != right["error"]["request_id"]
    assert uuid.UUID(left["error"]["request_id"]).version == uuid.UUID(right["error"]["request_id"]).version == 4


def test_enqueue_for_other_project_version_is_same_404_as_unknown_and_creates_no_job(tmp_path, request):
    env = _setup(tmp_path, request)
    doc_id, version_id = _ingest(env, OTHER_SCOPE)
    base = f"/api/v1/projects/{SCOPE.project_id}/documents"
    unknown = env.client.post(f"{base}/{uuid.uuid4()}/versions/{uuid.uuid4()}/extractions")
    foreign = env.client.post(f"{base}/{doc_id}/versions/{version_id}/extractions")
    assert unknown.status_code == foreign.status_code == 404
    left, right = unknown.json(), foreign.json()
    assert left["error"]["code"] == right["error"]["code"] == "not_found"
    assert {**left["error"], "request_id": None} == {**right["error"], "request_id": None}
    assert left["error"]["request_id"] != right["error"]["request_id"]
    assert env.engine.store.records == {}


def test_too_large_view_rejects_before_payload_load(tmp_path, request, monkeypatch):
    env = _setup(tmp_path, request)
    doc_id, version_id = _ingest(env)
    path = f"/api/v1/projects/{SCOPE.project_id}/documents/{doc_id}/versions/{version_id}/extractions"
    job_id = env.client.post(path).json()["job_id"]
    _drive(env, job_id)
    view = env.views._views[0].model_copy(update={"char_count": 2_000_001})
    env.views._views[0] = view
    called = False

    async def load_payload(*args):
        nonlocal called
        called = True
        raise AssertionError("payload must not be loaded")

    monkeypatch.setattr(env.extraction, "load_payload", load_payload)
    response = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/views/{view.id}")
    assert response.status_code == 413 and response.json()["error"]["code"] == "view_too_large"
    assert not called


@pytest.mark.parametrize("route", ["post", "get"])
def test_temporal_engine_routes_return_unavailable(tmp_path, request, route):
    env = _setup(tmp_path, request, temporal=True)
    if route == "post":
        doc_id, version_id = _ingest(env)
        url = f"/api/v1/projects/{SCOPE.project_id}/documents/{doc_id}/versions/{version_id}/extractions"
        response = env.client.post(url)
    else:
        response = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/jobs/{uuid.uuid4()}")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "engine_unavailable"
