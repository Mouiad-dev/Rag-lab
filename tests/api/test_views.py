import asyncio
import uuid
from datetime import UTC, datetime, timedelta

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
from rag_foundry_jobs.models import JobSpec, JobStatus, RetryPolicy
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


def _queue_jobs(env, scope, count, *, base=NOW):
    """Enqueue `count` jobs with distinct, increasing created_at values; returns ids oldest first."""

    async def run():
        ids = []
        for n in range(count):
            spec = JobSpec(
                job_type=EXTRACTION_JOB_TYPE,
                scope=scope,
                payload={"document_id": str(uuid.uuid4()), "version_id": str(uuid.uuid4())},
                idempotency_key=f"list-{uuid.uuid4()}",
                run_at=base,
                retry=RetryPolicy(),
            )
            record = await env.engine.enqueue(spec)
            stamp = base + timedelta(minutes=n)
            env.engine.store.records[record.job_id] = record.model_copy(
                update={"created_at": stamp, "updated_at": stamp}
            )
            ids.append(record.job_id)
        return ids

    return env.client.portal.call(run)


def test_list_jobs_newest_first_with_paging_and_no_payload(tmp_path, request):
    env = _setup(tmp_path, request)
    ids = _queue_jobs(env, SCOPE, 5)
    url = f"/api/v1/projects/{SCOPE.project_id}/jobs"
    full = env.client.get(url)
    assert full.status_code == 200
    body = full.json()
    assert [row["job_id"] for row in body] == ids[::-1]
    assert set(body[0]) == {"job_id", "job_type", "status", "attempt", "error_code", "created_at", "updated_at"}
    assert body[0]["job_type"] == EXTRACTION_JOB_TYPE and "payload" not in body[0]
    first = env.client.get(url, params={"limit": 2}).json()
    assert [row["job_id"] for row in first] == ids[::-1][:2]
    rest = env.client.get(url, params={"limit": 10, "before": first[-1]["created_at"]}).json()
    assert [row["job_id"] for row in rest] == ids[::-1][2:]


@pytest.mark.parametrize(
    "params", [{"limit": 101}, {"limit": 0}, {"before": "2026-12-04T00:00:00"}, {"before": "2026-12-04T00:00:00+02:00"}]
)
def test_list_jobs_rejects_bad_params(tmp_path, request, params):
    env = _setup(tmp_path, request)
    response = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/jobs", params=params)
    assert response.status_code == 422


def test_list_jobs_excludes_other_project(tmp_path, request):
    env = _setup(tmp_path, request)
    mine = _queue_jobs(env, SCOPE, 1)
    _queue_jobs(env, OTHER_SCOPE, 2)
    rows = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/jobs").json()
    assert [row["job_id"] for row in rows] == mine


def test_cancel_other_project_job_is_same_404_as_unknown(tmp_path, request):
    env = _setup(tmp_path, request)
    (foreign,) = _queue_jobs(env, OTHER_SCOPE, 1)
    base = f"/api/v1/projects/{SCOPE.project_id}/jobs"
    left = env.client.post(f"{base}/{uuid.uuid4()}/cancel")
    right = env.client.post(f"{base}/{foreign}/cancel")
    assert left.status_code == right.status_code == 404
    assert {**left.json()["error"], "request_id": None} == {**right.json()["error"], "request_id": None}
    assert env.engine.store.records[foreign].status is JobStatus.QUEUED


def test_cancel_queued_is_idempotent(tmp_path, request):
    env = _setup(tmp_path, request)
    (job_id,) = _queue_jobs(env, SCOPE, 1)
    url = f"/api/v1/projects/{SCOPE.project_id}/jobs/{job_id}/cancel"
    first = env.client.post(url)
    assert first.status_code == 200 and first.json()["status"] == "cancelled"
    second = env.client.post(url)
    assert second.status_code == 200 and second.json()["status"] == "cancelled"


def test_cancel_succeeded_job_is_unchanged(tmp_path, request):
    env = _setup(tmp_path, request)
    doc_id, version_id = _ingest(env)
    path = f"/api/v1/projects/{SCOPE.project_id}/documents/{doc_id}/versions/{version_id}/extractions"
    job_id = env.client.post(path).json()["job_id"]
    assert _drive(env, job_id).status is JobStatus.SUCCEEDED
    response = env.client.post(f"/api/v1/projects/{SCOPE.project_id}/jobs/{job_id}/cancel")
    assert response.status_code == 200 and response.json()["status"] == "succeeded"


@pytest.mark.parametrize("method", ["get", "post"])
def test_temporal_engine_job_list_and_cancel_unavailable(tmp_path, request, method):
    env = _setup(tmp_path, request, temporal=True)
    base = f"/api/v1/projects/{SCOPE.project_id}/jobs"
    response = env.client.get(base) if method == "get" else env.client.post(f"{base}/{uuid.uuid4()}/cancel")
    assert response.status_code == 503 and response.json()["error"]["code"] == "engine_unavailable"


def test_list_jobs_cursor_pages_through_identical_timestamps(tmp_path, request):
    env = _setup(tmp_path, request)
    ids = []
    for _ in range(5):
        ids += _queue_jobs(env, SCOPE, 1)  # every job has created_at == NOW
    url = f"/api/v1/projects/{SCOPE.project_id}/jobs"
    seen, params = [], {"limit": 2}
    while True:
        page = env.client.get(url, params=params).json()
        if not page:
            break
        seen += [row["job_id"] for row in page]
        params = {"limit": 2, "before": page[-1]["created_at"], "before_id": page[-1]["job_id"]}
    assert seen == sorted(ids, reverse=True)
    alone = env.client.get(url, params={"before_id": ids[0]})
    assert alone.status_code == 422
