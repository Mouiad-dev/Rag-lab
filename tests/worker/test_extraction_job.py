import asyncio
from datetime import UTC, datetime

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_ingestion import IntakeService
from rag_foundry_ingestion.extract import ExtractionLimits
from rag_foundry_ingestion.extraction import ExtractionService
from rag_foundry_jobs.extraction import (
    EXTRACTION_JOB_TYPE,
    ExtractionJobPayload,
    extraction_idempotency_key,
)
from rag_foundry_jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_jobs.ports import JobError
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_storage import LocalObjectStore
from rag_foundry_worker.extraction_job import ExtractionJobHandler, build_extraction_service
from rag_foundry_worker.jobs.memory import InMemoryJobEngine

SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)
OTHER_SCOPE = Scope(tenant_id="7f6a1c2e-3b4d-4e5f-8a9b-0c1d2e3f4a5b", project_id="9e8d7c6b-5a4f-4e3d-9c2b-1a0f9e8d7c6b")
NOW = datetime(2026, 12, 4, tzinfo=UTC)
TEXT = b"hello extraction\n"


class Stream:
    def __init__(self, data):
        self.data = data

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        yield self.data


class Context:
    scope = SCOPE
    job_id = "job-1"
    run_id = "run-1"
    attempt = 1
    sandbox = None

    def __init__(self):
        self.cancelled = asyncio.Event()

    async def heartbeat(self):
        return None


class AllowScope:
    async def check(self, scope):
        return None


class Env:
    pass


async def _ingest(env, scope, media="text/plain", name="a.txt"):
    out = await env.intake.ingest(scope, Stream(TEXT), media_type=media, filename=name)
    return out.document.id, out.version.id


def _spec(document_id, version_id):
    return JobSpec(
        job_type=EXTRACTION_JOB_TYPE,
        scope=SCOPE,
        payload={"document_id": document_id, "version_id": version_id},
        idempotency_key=extraction_idempotency_key(document_id, version_id),
        run_at=NOW,
        retry=RetryPolicy(max_attempts=3, backoff_s=0, backoff_factor=1, max_backoff_s=0),
    )


def _setup(tmp_path, *, extractors=None):
    env = Env()
    store = LocalObjectStore(tmp_path)
    docs = InMemoryDocumentRepository((SCOPE, OTHER_SCOPE))
    env.views = InMemoryExtractionRepository(docs)
    uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=env.views)
    env.intake = IntakeService(store, uow, max_bytes=100_000)
    if extractors is None:

        def service_factory():
            return build_extraction_service(store, uow)
    else:

        def service_factory():
            return ExtractionService(store, uow, extractors=extractors, limits=ExtractionLimits())

    registry = JobRegistry()
    registry.register(EXTRACTION_JOB_TYPE, ExtractionJobHandler(service_factory))
    env.registry = registry
    env.engine = InMemoryJobEngine(registry, AllowScope(), lambda: NOW)
    return env


async def _wait_for(engine, job_id):
    for _ in range(200):
        record = await engine.get(job_id, SCOPE)
        if record.status in {JobStatus.SUCCEEDED, JobStatus.FAILED}:
            return record
        await asyncio.sleep(0.005)
    raise AssertionError("extraction job did not finish")


async def _run_job(env, spec):
    queued = await env.engine.enqueue(spec)
    stop = asyncio.Event()
    worker = asyncio.create_task(env.engine.run_worker(stop))
    try:
        return await _wait_for(env.engine, queued.job_id)
    finally:
        stop.set()
        await worker


def test_txt_version_succeeds_and_creates_view(tmp_path):
    async def run():
        env = _setup(tmp_path)
        doc_id, ver_id = await _ingest(env, SCOPE)
        record = await _run_job(env, _spec(doc_id, ver_id))
        assert record.status is JobStatus.SUCCEEDED
        assert len(env.views._views) == 1
        assert env.views._views[0].document_version_id == ver_id

    asyncio.run(run())


def test_same_idempotency_key_returns_same_job(tmp_path):
    async def run():
        env = _setup(tmp_path)
        doc_id, ver_id = await _ingest(env, SCOPE)
        first = await env.engine.enqueue(_spec(doc_id, ver_id))
        second = await env.engine.enqueue(_spec(doc_id, ver_id))
        assert second.job_id == first.job_id

    asyncio.run(run())


def test_unsupported_media_fails_without_retry(tmp_path):
    async def run():
        env = _setup(tmp_path, extractors={})  # no extractor registered for any media type
        doc_id, ver_id = await _ingest(env, SCOPE)
        record = await _run_job(env, _spec(doc_id, ver_id))
        assert record.status is JobStatus.FAILED
        assert record.last_error_code == "unsupported_extractor"
        assert record.attempt == 1
        assert not env.views._views

    asyncio.run(run())


def test_other_scope_version_is_not_found(tmp_path):
    async def run():
        env = _setup(tmp_path)
        # The version exists, but only under another tenant and project.
        doc_id, ver_id = await _ingest(env, OTHER_SCOPE)
        record = await _run_job(env, _spec(doc_id, ver_id))
        assert record.status is JobStatus.FAILED
        assert record.last_error_code == "extraction_source_not_found"
        assert not env.views._views

    asyncio.run(run())


def test_unexpected_error_is_retried(tmp_path):
    """A transient non-extraction error (e.g. DB/IO) is not mapped to a final code, so the engine retries."""

    async def run():
        env = _setup(tmp_path)
        doc_id, ver_id = await _ingest(env, SCOPE)
        real_factory = env.registry.get(EXTRACTION_JOB_TYPE)._service_factory
        calls = {"n": 0}

        def flaky_factory():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("transient storage failure")
            return real_factory()

        registry = JobRegistry()
        registry.register(EXTRACTION_JOB_TYPE, ExtractionJobHandler(flaky_factory))
        env.engine = InMemoryJobEngine(registry, AllowScope(), lambda: NOW)
        record = await _run_job(env, _spec(doc_id, ver_id))
        assert record.status is JobStatus.SUCCEEDED
        assert record.attempt == 3
        assert len(env.views._views) == 1

    asyncio.run(run())


def test_extra_payload_key_is_rejected(tmp_path):
    env = _setup(tmp_path)
    with pytest.raises(JobError) as error:
        env.registry.validate_payload(EXTRACTION_JOB_TYPE, {"document_id": "d", "version_id": "v", "extra": 1})
    assert error.value.code == "job_payload_invalid"


def test_payload_contract_bounds_and_idempotency_key():
    assert ExtractionJobPayload(document_id="d", version_id="v")
    assert extraction_idempotency_key("d", "v") == "extract:d:v"
    with pytest.raises(ValueError):
        ExtractionJobPayload(document_id="", version_id="v")
    with pytest.raises(ValueError):
        ExtractionJobPayload(document_id="x" * 201, version_id="v")
