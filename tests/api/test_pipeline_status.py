"""pipeline-status and "index my files" over the in-memory repositories and the in-memory job engine."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_clock, get_embedding_profile, get_job_queue, get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain import index_testing
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.index_testing import InMemoryIndexRepository, make_chunk, make_new_index_version
from rag_foundry_domain.indexing import NewIndexVersion
from rag_foundry_domain.testing import (
    InMemoryDocumentRepository,
    InMemoryExtractionRepository,
    make_new_extraction,
    make_new_version,
)
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_jobs.extraction import EXTRACTION_JOB_TYPE, ExtractionJobPayload
from rag_foundry_jobs.index_build import INDEX_BUILD_JOB_TYPE, IndexBuildJobPayload
from rag_foundry_jobs.models import JobSpec, JobStatus
from rag_foundry_jobs.ports import JobError
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_providers.fake import fake_embedding_profile
from rag_foundry_worker.jobs.memory import InMemoryJobEngine

TENANT = str(uuid.uuid4())
SCOPE = Scope(tenant_id=TENANT, project_id=str(uuid.uuid4()))
OTHER_PROJECT = Scope(tenant_id=TENANT, project_id=str(uuid.uuid4()))
OTHER_TENANT = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
STATUS = f"/api/v1/projects/{SCOPE.project_id}/pipeline-status"
INDEX = f"/api/v1/projects/{SCOPE.project_id}/index-versions"


class _Handler:
    needs_sandbox = None

    def __init__(self, payload_model):
        self.payload_model = payload_model

    async def run(self, ctx, payload):
        raise AssertionError("no worker runs in these tests")


class _Guard:
    async def check(self, scope):
        return None


class Env:
    def __init__(self, request, *, roles=("admin",), engine="postgres", storage=True, jobs=True):
        docs = InMemoryDocumentRepository((SCOPE, OTHER_PROJECT, OTHER_TENANT))
        views = InMemoryExtractionRepository(docs)
        self.uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=views, indexes=InMemoryIndexRepository(views))
        registry = JobRegistry()
        registry.register(EXTRACTION_JOB_TYPE, _Handler(ExtractionJobPayload))
        registry.register(INDEX_BUILD_JOB_TYPE, _Handler(IndexBuildJobPayload))
        registry.register("other.job", _Handler(ExtractionJobPayload))
        self.now = datetime.now(UTC)
        self.jobs = InMemoryJobEngine(registry, _Guard(), lambda: self.now)
        self.profile = fake_embedding_profile("test", dim=4)
        app = create_app(Settings(environment="test", job_engine=engine))
        app.dependency_overrides[get_auth_context] = lambda: AuthContext(
            tenant_id=TENANT, project_ids=(SCOPE.project_id,), actor_id="u-1", roles=frozenset(roles)
        )
        app.dependency_overrides[get_uow] = lambda: self.uow if storage else None
        app.dependency_overrides[get_job_queue] = lambda: self.jobs if jobs else None
        app.dependency_overrides[get_clock] = lambda: lambda: self.now
        app.dependency_overrides[get_embedding_profile] = lambda: self.profile
        self.client = TestClient(app)
        self.client.__enter__()
        request.addfinalizer(lambda: self.client.__exit__(None, None, None))

    def call(self, fn, *args):
        return self.client.portal.call(fn, *args)

    def add_file(self, tag, *, scope=SCOPE, document_id=None, read=True, pages=None):
        async def work():
            async with self.uow() as unit:
                new = make_new_version(tag, name=f"{tag}-secret-name.txt")
                if document_id is None:
                    out = await unit.documents.create_document_or_get(scope, new, display_name=f"{tag}-secret-name")
                else:
                    out = await unit.documents.add_version_or_get(scope, document_id, new)
                view = None
                if read:
                    extraction = make_new_extraction(out.version, tag=tag).model_copy(update={"page_count": pages})
                    view = (await unit.extractions.create_view_or_get(scope, extraction)).view
                await unit.commit()
                return out, view

        return self.call(work)

    def start_build(self, view_ids, planned=None, scope=SCOPE, *, size=800, overlap=100):
        """A version whose settings match what the route asks for, so that it can satisfy a request."""
        from rag_foundry_chunking import RecursiveConfig
        from rag_foundry_domain.indexing import embedding_key_for

        config = RecursiveConfig(chunk_size=size, chunk_overlap=overlap).model_dump_json()
        import hashlib

        new = NewIndexVersion(
            **{
                **make_new_index_version(tuple(sorted(view_ids))).model_dump(),
                "chunker_config_json": config,
                "chunker_config_sha256": hashlib.sha256(config.encode()).hexdigest(),
                "embedding_key": embedding_key_for(self.profile.provider, self.profile.model, 4),
                "planned_chunk_count": planned,
            }
        )
        return self.write("create_index_version", scope, new)

    def write(self, method, *args):
        async def work():
            async with self.uow() as unit:
                result = await getattr(unit.indexes, method)(*args)
                await unit.commit()
                return result

        return self.call(work)

    def save(self, version, view_id, ordinal, scope=SCOPE):
        self.write("add_chunks", scope, version.id, (make_chunk(view_id, ordinal, (1, 0, 0, 0)),))

    def finish(self, job_id, status, code=None, *, at=None):
        record = self.jobs.store.records[job_id]
        self.jobs.store.records[job_id] = record.model_copy(
            update={"status": status, "last_error_code": code, "updated_at": at or self.now}
        )

    def status(self):
        response = self.client.get(STATUS)
        assert response.status_code == 200, response.text
        return response.json()

    def index(self):
        response = self.client.post(INDEX)
        assert response.status_code == 202, response.text
        return response.json()["job_id"]


def _code(response):
    return response.status_code, response.json()["error"]["code"]


def test_empty_project_reports_zero_counts_and_null_unknowns(request):
    body = Env(request, roles=("member",)).status()
    assert body["contract_version"] == "1.0"
    assert body["files"] == {"count": 0, "versions": 0, "last_added_at": None}
    assert body["reading"] == {"files_read": 0, "files_waiting": 0, "pages": None, "chars": 0, "blocks": 0}
    assert body["index"] == {"ready": None, "building": None, "files_not_indexed": 0}
    assert body["jobs"] == []


def test_numbers_follow_files_reading_and_build(request):
    env = Env(request, roles=("member",))
    _, a = env.add_file("a", pages=3)
    out_b, b = env.add_file("b")
    env.add_file("c", read=False)
    body = env.status()
    assert body["files"]["count"] == body["files"]["versions"] == 3
    assert body["files"]["last_added_at"] is not None
    assert body["reading"] == {"files_read": 2, "files_waiting": 1, "pages": 3, "chars": 20, "blocks": 2}
    assert body["index"]["files_not_indexed"] == 2

    version = env.start_build((a.id, b.id), planned=2)
    building = env.status()["index"]["building"]
    assert (building["id"], building["chunks_saved"], building["chunks_planned"], building["files"]) == (
        version.id,
        0,
        2,
        2,
    )
    env.save(version, a.id, 0)
    assert env.status()["index"]["building"]["chunks_saved"] == 1
    env.save(version, b.id, 1)
    env.write("mark_ready", SCOPE, version.id)
    index = env.status()["index"]
    assert index["building"] is None and index["files_not_indexed"] == 0
    ready = index["ready"]
    assert (ready["id"], ready["chunk_count"], ready["files"], ready["chunker_id"]) == (version.id, 2, 2, "C05")
    assert ready["embedding_dim"] == 4 and ready["build_ms"] >= 0

    env.add_file("b2", document_id=out_b.document.id)
    body = env.status()
    assert body["files"]["count"] == 3 and body["files"]["versions"] == 4
    assert body["index"]["files_not_indexed"] == 1


def test_failed_build_is_not_shown_and_old_index_stays(request):
    env = Env(request)
    _, a = env.add_file("a")
    good = env.start_build((a.id,), planned=1)
    env.save(good, a.id, 0)
    env.write("mark_ready", SCOPE, good.id)
    bad = env.start_build((a.id,), planned=5)
    assert env.status()["index"]["building"]["id"] == bad.id
    env.write("mark_failed", SCOPE, bad.id)
    index = env.status()["index"]
    assert index["building"] is None and index["ready"]["id"] == good.id


def test_the_newer_build_wins_when_the_clock_does_not_move(request, monkeypatch):
    # Windows clocks can give two versions the same time; the in-memory repository must keep their order.
    class Stopped(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    env = Env(request)
    moment = env.now
    monkeypatch.setattr(index_testing, "datetime", Stopped)
    _, a = env.add_file("a")
    good = env.start_build((a.id,), planned=1)
    env.save(good, a.id, 0)
    env.write("mark_ready", SCOPE, good.id)
    for _ in range(6):
        newest = env.start_build((a.id,), planned=5)
        assert env.status()["index"]["building"]["id"] == newest.id


def test_build_left_by_a_killed_worker_disappears_after_the_job_limit(request):
    env = Env(request)
    _, a = env.add_file("a")
    env.start_build((a.id,), planned=5)
    env.now += timedelta(minutes=29)
    assert env.status()["index"]["building"] is not None
    env.now += timedelta(minutes=2)
    assert env.status()["index"]["building"] is None


def test_build_of_an_ended_job_is_not_shown(request):
    env = Env(request)
    _, a = env.add_file("a")
    job = env.index()
    env.finish(job, JobStatus.RUNNING)
    env.now = datetime.now(UTC)
    killed = env.start_build((a.id,), planned=5)  # attempt 1: the worker is killed here
    assert env.status()["index"]["building"]["id"] == killed.id
    second = env.start_build((a.id,), planned=5)  # attempt 2
    assert env.status()["index"]["building"]["id"] == second.id
    env.write("mark_failed", SCOPE, second.id)
    env.now = datetime.now(UTC) + timedelta(seconds=1)
    env.finish(job, JobStatus.FAILED, "provider_unavailable")
    assert env.status()["index"]["building"] is None

    env.now += timedelta(minutes=20)
    body = env.status()
    assert body["index"]["building"] is None and body["jobs"] == []
    # A new request is active, but it was queued after the dead build started, so it does not bring it back.
    assert env.index() != job
    assert env.status()["index"]["building"] is None


def test_command_line_build_without_a_job_stays_visible(request):
    env = Env(request)
    _, a = env.add_file("a")
    old = env.index()
    env.finish(old, JobStatus.SUCCEEDED, at=env.now - timedelta(minutes=1))
    build = env.start_build((a.id,), planned=5)
    assert env.status()["index"]["building"]["id"] == build.id


def test_build_that_finishes_between_the_reads_is_shown_as_ready(request):
    env = Env(request)
    _, a = env.add_file("a")
    job = env.index()
    env.finish(job, JobStatus.RUNNING)
    version = env.start_build((a.id,), planned=1)
    env.save(version, a.id, 0)
    listed = env.jobs.list_recent

    async def finish_before_second_read(scope, *, job_types, ended_since, limit):
        if job_types == (INDEX_BUILD_JOB_TYPE,):
            async with env.uow() as unit:
                await unit.indexes.mark_ready(SCOPE, version.id)
                await unit.commit()
            env.now = datetime.now(UTC) + timedelta(seconds=1)
            env.finish(job, JobStatus.SUCCEEDED)
        return await listed(scope, job_types=job_types, ended_since=ended_since, limit=limit)

    env.jobs.list_recent = finish_before_second_read
    index = env.status()["index"]
    assert index["building"] is None and index["ready"]["id"] == version.id and index["files_not_indexed"] == 0


def test_other_projects_never_count_and_no_names_leak(request):
    env = Env(request)
    for scope in (OTHER_PROJECT, OTHER_TENANT):
        _, view = env.add_file(f"x-{scope.project_id[:4]}", scope=scope)
        env.start_build((view.id,), planned=1, scope=scope)
    body = env.status()
    assert body["files"]["count"] == body["reading"]["files_read"] == body["index"]["files_not_indexed"] == 0
    assert body["index"]["building"] is None
    assert _code(env.client.post(INDEX)) == (409, "nothing_to_index")

    env.add_file("mine")
    job_id = env.index()
    assert "secret-name" not in env.client.get(STATUS).text
    payload = env.jobs.store.specs[job_id].payload
    assert len(payload["extraction_view_ids"]) == 1
    for method, path in (("GET", "pipeline-status"), ("POST", "index-versions")):
        url = f"/api/v1/projects/{OTHER_PROJECT.project_id}/{path}"
        assert _code(env.client.request(method, url)) == (404, "not_found")


def test_jobs_are_recent_pipeline_jobs_only(request):
    env = Env(request, roles=("member",))
    start = env.now

    def add(n, job_type, scope=SCOPE):
        payload = {"document_id": f"d{n}", "version_id": "v"}
        if job_type == INDEX_BUILD_JOB_TYPE:
            payload = {"source_index_version_id": f"s{n}", "chunk_size": 400, "chunk_overlap": 0}
        env.now = start + timedelta(seconds=n)
        spec = JobSpec(job_type=job_type, scope=scope, payload=payload, idempotency_key=f"k{n}", run_at=env.now)
        return env.call(env.jobs.enqueue, spec).job_id

    old_active, old_ended = add(0, EXTRACTION_JOB_TYPE), add(1, EXTRACTION_JOB_TYPE)
    failed = add(2, INDEX_BUILD_JOB_TYPE)
    add(3, "other.job")
    add(4, EXTRACTION_JOB_TYPE, OTHER_PROJECT)
    env.now = start + timedelta(minutes=30)
    env.finish(old_ended, JobStatus.SUCCEEDED, at=start + timedelta(minutes=14))
    env.finish(failed, JobStatus.FAILED, "provider_unavailable", at=start + timedelta(minutes=16))
    jobs = env.status()["jobs"]
    assert [j["job_id"] for j in jobs] == [failed, old_active]
    assert (jobs[0]["status"], jobs[0]["error_code"]) == ("failed", "provider_unavailable")
    for n in range(10, 35):
        add(n, EXTRACTION_JOB_TYPE)
        env.finish(env.jobs.store.idempotency[f"{SCOPE.tenant_id}:{SCOPE.project_id}", f"k{n}"][0], JobStatus.FAILED)
    jobs = env.status()["jobs"]
    assert len(jobs) == 20 and jobs[-1]["job_id"] == old_active  # 25 newer ended jobs do not push it out
    assert [j["created_at"] for j in jobs] == sorted((j["created_at"] for j in jobs), reverse=True)


def test_jobs_are_null_when_this_server_cannot_read_them(request):
    assert Env(request, engine="temporal").status()["jobs"] is None
    assert Env(request, jobs=False).status()["jobs"] is None


def test_storage_errors(request):
    env = Env(request, storage=False)
    assert _code(env.client.get(STATUS)) == (503, "storage_unavailable")
    assert _code(env.client.post(INDEX)) == (503, "storage_unavailable")
    assert _code(Env(request, engine="temporal").client.post(INDEX)) == (503, "engine_unavailable")
    env = Env(request)

    async def broken(*args, **kwargs):
        raise JobError("job_store_unavailable")

    env.add_file("a")
    env.jobs.list_recent = env.jobs.enqueue = broken
    assert _code(env.client.get(STATUS)) == (503, "storage_unavailable")
    assert _code(env.client.post(INDEX)) == (503, "storage_unavailable")


def test_member_cannot_index(request):
    env = Env(request, roles=("member",))
    env.add_file("a")
    assert _code(env.client.post(INDEX)) == (403, "forbidden")
    assert env.jobs.store.records == {}


def test_only_unread_files_is_nothing_to_index(request):
    env = Env(request)
    env.add_file("a", read=False)
    assert _code(env.client.post(INDEX)) == (409, "nothing_to_index")


def test_more_than_100_files_is_refused(request):
    env = Env(request)
    for n in range(100):
        env.add_file(f"f{n}")
    assert len(env.jobs.store.specs[env.index()].payload["extraction_view_ids"]) == 100
    env.add_file("one-more")
    assert _code(env.client.post(INDEX)) == (422, "too_many_views")
    assert len(env.jobs.store.records) == 1


def test_index_pins_newest_views_and_project_piece_settings(request):
    env = Env(request)
    out, _old = env.add_file("a")
    _, b = env.add_file("b")
    _, a2 = env.add_file("a2", document_id=out.document.id)

    async def set_controls():
        async with env.uow() as unit:
            for control, value in (("piece_size", "400"), ("piece_overlap", "60")):
                await unit.controls.set_project(SCOPE, control, value, locked=False, actor="u-1", now=env.now)
            await unit.commit()

    env.call(set_controls)
    spec = env.jobs.store.specs[env.index()]
    assert spec.job_type == INDEX_BUILD_JOB_TYPE and spec.scope == SCOPE
    assert spec.payload == {
        "extraction_view_ids": sorted((a2.id, b.id)),
        "chunk_size": 400,
        "chunk_overlap": 60,
    }


def test_double_click_returns_the_same_job(request):
    env = Env(request)
    env.add_file("a")
    first = env.index()
    assert env.index() == first
    env.finish(first, JobStatus.RUNNING)
    assert env.index() == first
    assert len(env.jobs.store.records) == 1


@pytest.mark.parametrize("ended", [JobStatus.FAILED, JobStatus.CANCELLED])
def test_a_failed_or_cancelled_job_can_be_retried(request, ended):
    env = Env(request)
    env.add_file("a")
    first = env.index()
    env.finish(first, ended)
    second = env.index()
    assert second != first and env.index() == second
    env.finish(second, ended)
    assert env.index() not in (first, second)
    assert len(env.jobs.store.records) == 3


def test_finished_job_is_reused_until_its_index_is_replaced(request):
    env = Env(request)
    _, a = env.add_file("a")
    first = env.index()
    version = env.start_build((a.id,), planned=1)
    env.save(version, a.id, 0)
    env.write("mark_ready", SCOPE, version.id)
    env.finish(first, JobStatus.SUCCEEDED)
    assert env.index() == first

    other = env.start_build((a.id,), planned=1, size=400, overlap=0)
    env.save(other, a.id, 0)
    env.write("mark_ready", SCOPE, other.id)
    assert env.index() != first


def test_new_file_version_starts_a_new_job(request):
    env = Env(request)
    out, _ = env.add_file("a")
    first = env.index()
    env.add_file("a2", document_id=out.document.id, read=False)
    assert _code(env.client.post(INDEX)) == (409, "nothing_to_index")
    _, view = env.add_file("a3", document_id=out.document.id)
    second = env.index()
    assert second != first
    assert env.jobs.store.specs[second].payload["extraction_view_ids"] == [view.id]
