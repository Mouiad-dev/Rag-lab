import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_extraction_service, get_intake_service, get_job_queue
from rag_foundry_api.main import create_app
from rag_foundry_chunking._units import LabRegexTokenizer
from rag_foundry_chunking.json_structure import JsonStructureChunker
from rag_foundry_chunking.llm_boundaries import LlmBoundaryChunker
from rag_foundry_chunking.semantic import SemanticChunker
from rag_foundry_chunking.sentence import SentenceChunker
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_ingestion import IntakeService
from rag_foundry_jobs.extraction import EXTRACTION_JOB_TYPE
from rag_foundry_jobs.models import JobStatus
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_storage import LocalObjectStore
from rag_foundry_worker.extraction_job import ExtractionJobHandler, build_extraction_service
from rag_foundry_worker.jobs.memory import InMemoryJobEngine

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER_SCOPE = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))


class AllowScope:
    async def check(self, scope):
        return None


class Env:
    pass


def _setup(tmp_path, request):
    env = Env()
    store = LocalObjectStore(tmp_path)
    docs = InMemoryDocumentRepository((SCOPE, OTHER_SCOPE))
    env.views = InMemoryExtractionRepository(docs)
    uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=env.views)
    env.intake = IntakeService(store, uow, max_bytes=100_000)
    env.extraction = build_extraction_service(store, uow)
    registry = JobRegistry()
    registry.register(EXTRACTION_JOB_TYPE, ExtractionJobHandler(lambda: build_extraction_service(store, uow)))
    env.engine = InMemoryJobEngine(registry, AllowScope(), lambda: datetime.now(UTC))
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id,
        project_ids=(SCOPE.project_id, OTHER_SCOPE.project_id),
        actor_id="test",
    )
    app.dependency_overrides[get_intake_service] = lambda: env.intake
    app.dependency_overrides[get_extraction_service] = lambda: env.extraction
    app.dependency_overrides[get_job_queue] = lambda: env.engine
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


def _view(env, text, scope=SCOPE, media="text/plain"):
    response = env.client.post(
        f"/api/v1/projects/{scope.project_id}/documents",
        files={"file": ("source.md" if media == "text/markdown" else "a.txt", text.encode(), media)},
    )
    assert response.status_code in (200, 201), response.text
    document_id, version_id = response.json()["document_id"], response.json()["version_id"]
    queued = env.client.post(
        f"/api/v1/projects/{scope.project_id}/documents/{document_id}/versions/{version_id}/extractions"
    )
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]

    async def wait_for_job():
        stop = asyncio.Event()
        worker = asyncio.create_task(env.engine.run_worker(stop))
        try:
            for _ in range(200):
                record = await env.engine.get(job_id, scope)
                if record.status in {JobStatus.SUCCEEDED, JobStatus.FAILED}:
                    return record
                await asyncio.sleep(0.005)
            raise AssertionError("extraction job did not finish")
        finally:
            stop.set()
            await worker

    record = env.client.portal.call(wait_for_job)
    assert record.status is JobStatus.SUCCEEDED
    listed = env.client.get(f"/api/v1/projects/{scope.project_id}/versions/{version_id}/views")
    assert listed.status_code == 200 and listed.json()
    return listed.json()[0]["id"]


def _preview(env, view_id, strategies, scope=SCOPE):
    return env.client.post(
        f"/api/v1/projects/{scope.project_id}/chunking:preview",
        json={"view_id": view_id, "strategies": strategies},
    )


def _strategy(label, technique_id, config=None):
    return {"label": label, "technique_id": technique_id, "config": config or {}}


def test_fixed_and_sentence_chunkers_return_valid_spans(tmp_path, request):
    env = _setup(tmp_path, request)
    view_id = _view(env, "First sentence. Second sentence.")
    response = _preview(
        env,
        view_id,
        [_strategy("fixed", "C01", {"chunk_size": 12}), _strategy("sentence", SentenceChunker.manifest.technique_id)],
    )
    assert response.status_code == 200, response.text
    for strategy in response.json()["strategies"]:
        assert strategy["status"] == "ok"
        assert strategy["chunks"]
        assert all(0 <= c["start"] < c["end"] <= len("First sentence. Second sentence.") for c in strategy["chunks"])


def test_arabic_offsets_use_code_points(tmp_path, request):
    env = _setup(tmp_path, request)
    text = "\u0645\u0631\u062d\u0628\u0627 \u0628\u0627\u0644\u0639\u0627\u0644\u0645"
    view_id = _view(env, text)
    response = _preview(env, view_id, [_strategy("fixed", "C01", {"chunk_size": 8})])
    assert response.status_code == 200, response.text
    chunks = response.json()["strategies"][0]["chunks"]
    assert chunks and all(0 <= chunk["start"] < chunk["end"] <= len(text) for chunk in chunks)


@pytest.mark.parametrize("plugin", [LlmBoundaryChunker, SemanticChunker])
def test_model_based_chunkers_require_models(tmp_path, request, monkeypatch, plugin):
    env = _setup(tmp_path, request)
    view_id = _view(env, "A sentence for offline chunking.")
    provider_calls = 0

    async def provider_call(*args, **kwargs):
        nonlocal provider_calls
        provider_calls += 1
        raise AssertionError("preview must not call a model")

    monkeypatch.setattr(plugin, "chunk_with_models", provider_call)
    response = _preview(env, view_id, [_strategy("model", plugin.manifest.technique_id)])
    assert response.status_code == 200, response.text
    result = response.json()["strategies"][0]
    assert result["status"] == "requires_models"
    assert result["chunks"] == []
    assert provider_calls == 0


def test_json_structure_chunker_is_not_applicable_to_plain_text(tmp_path, request):
    env = _setup(tmp_path, request)
    view_id = _view(env, "This is not JSON.")
    response = _preview(env, view_id, [_strategy("json", JsonStructureChunker.manifest.technique_id)])
    assert response.status_code == 200, response.text
    assert response.json()["strategies"][0]["status"] == "not_applicable"


@pytest.mark.parametrize("technique_id", ["C11", "UNKNOWN"])
def test_unavailable_strategies_return_unknown_strategy(tmp_path, request, technique_id):
    env = _setup(tmp_path, request)
    view_id = _view(env, "A sentence.")
    response = _preview(env, view_id, [_strategy("unavailable", technique_id)])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unknown_strategy"


def test_non_chunking_technique_returns_unknown_strategy(tmp_path, request):
    env = _setup(tmp_path, request)
    view_id = _view(env, "A sentence.")
    response = _preview(env, view_id, [_strategy("retrieval", "R01")])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unknown_strategy"


def test_invalid_config_returns_validation_message(tmp_path, request):
    env = _setup(tmp_path, request)
    view_id = _view(env, "A sentence.")
    response = _preview(env, view_id, [_strategy("fixed", "C01", {"chunk_size": 1})])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_config"
    assert "chunk_size" in response.json()["error"]["message"]


def test_five_strategies_are_rejected(tmp_path, request):
    env = _setup(tmp_path, request)
    view_id = _view(env, "A sentence.")
    strategies = [_strategy(str(index), "C01") for index in range(5)]
    response = _preview(env, view_id, strategies)
    assert response.status_code == 422


def test_fixed_small_chunks_report_too_many_chunks(tmp_path, request):
    env = _setup(tmp_path, request)
    view_id = _view(env, "word " * 8_200)
    response = _preview(env, view_id, [_strategy("tiny", "C01", {"chunk_size": 8})])
    assert response.status_code == 200, response.text
    result = response.json()["strategies"][0]
    assert result["status"] == "too_many_chunks"
    assert result["chunks"] == []


def test_markdown_hierarchy_returns_heading_and_parent_labels(tmp_path, request):
    env = _setup(tmp_path, request)
    markdown = "# Heading\n\n" + ("A useful sentence here. " * 30)
    view_id = _view(env, markdown, media="text/markdown")
    response = _preview(env, view_id, [_strategy("markdown", "C18")])
    assert response.status_code == 200, response.text
    result = response.json()["strategies"][0]
    assert result["status"] == "ok"
    assert result["parents"]
    assert result["chunks"]
    assert all(chunk["parent_id"] and chunk["heading_path"] for chunk in result["chunks"])
    assert result["chunks"][0]["heading_path"] == ["Heading"]
    parents = {parent["id"]: parent for parent in result["parents"]}
    assert all(parent["id"].startswith("p") for parent in parents.values())
    for chunk in result["chunks"]:
        parent = parents[chunk["parent_id"]]
        assert 0 <= parent["start"] <= chunk["start"] < chunk["end"] <= parent["end"] <= len(markdown)


def test_unknown_and_other_project_views_have_same_404_body(tmp_path, request):
    env = _setup(tmp_path, request)
    foreign_view_id = _view(env, "Foreign project text.", scope=OTHER_SCOPE)
    unknown = _preview(env, str(uuid.uuid4()), [_strategy("fixed", "C01")])
    foreign = _preview(env, foreign_view_id, [_strategy("fixed", "C01")])
    assert unknown.status_code == foreign.status_code == 404
    left, right = unknown.json(), foreign.json()
    assert {**left["error"], "request_id": None} == {**right["error"], "request_id": None}
    assert left["error"]["request_id"] != right["error"]["request_id"]
    assert uuid.UUID(left["error"]["request_id"]).version == 4
    assert uuid.UUID(right["error"]["request_id"]).version == 4


def test_token_count_uses_lab_regex_tokenizer(tmp_path, request):
    env = _setup(tmp_path, request)
    text = "one two three four five six"
    view_id = _view(env, text)
    response = _preview(env, view_id, [_strategy("fixed", "C01", {"chunk_size": 12})])
    assert response.status_code == 200, response.text
    chunks = response.json()["strategies"][0]["chunks"]
    tokenizer = LabRegexTokenizer()
    assert chunks
    for chunk in chunks:
        assert chunk["token_count"] == len(tokenizer.token_spans(text[chunk["start"] : chunk["end"]]))
    assert any(chunk["token_count"] > 0 for chunk in chunks)


def test_arabic_sentence_chunker_offsets_in_bounds(tmp_path, request):
    env = _setup(tmp_path, request)
    text = (
        "\u0645\u0631\u062d\u0628\u0627 "
        "\u0628\u0627\u0644\u0639\u0627\u0644\u0645. \u0646\u0639\u0645 \u0647\u0630\u0627 \u0646\u0635."
    )
    view_id = _view(env, text)
    response = _preview(env, view_id, [_strategy("s", SentenceChunker.manifest.technique_id)])
    assert response.status_code == 200, response.text
    chunks = response.json()["strategies"][0]["chunks"]
    assert chunks and all(0 <= c["start"] < c["end"] <= len(text) for c in chunks)
    assert all(text[c["start"] : c["end"]].strip() for c in chunks)


def test_plugin_work_runs_in_a_thread(tmp_path, request, monkeypatch):
    env = _setup(tmp_path, request)
    view_id = _view(env, "A sentence here.")
    calls = []
    real = asyncio.to_thread

    async def spy(func, *args, **kwargs):
        calls.append(func)
        return await real(func, *args, **kwargs)

    monkeypatch.setattr("rag_foundry_api.chunking.asyncio.to_thread", spy)
    response = _preview(env, view_id, [_strategy("fixed", "C01")])
    assert response.status_code == 200, response.text
    assert [f.__name__ for f in calls if f.__name__ == "_run_plugin"] == ["_run_plugin"]


def test_scope_comes_from_auth_not_body(tmp_path, request):
    env = _setup(tmp_path, request)
    view_id = _view(env, "Foreign project text.", scope=OTHER_SCOPE)
    response = env.client.post(
        f"/api/v1/projects/{SCOPE.project_id}/chunking:preview",
        json={"view_id": view_id, "strategies": [_strategy("fixed", "C01")], "project_id": OTHER_SCOPE.project_id},
    )
    assert response.status_code == 422
    foreign_via_path = _preview(env, view_id, [_strategy("fixed", "C01")], scope=SCOPE)
    assert foreign_via_path.status_code == 404


def test_container_loads_catalogue_from_other_working_directory(tmp_path, monkeypatch):
    from rag_foundry_api.container import open_container
    from rag_foundry_domain.runtime_settings import RuntimeSettings

    monkeypatch.chdir(tmp_path)

    async def run():
        async with open_container(Settings(environment="test"), (RuntimeSettings(), frozenset())) as container:
            return container.chunking_registry

    registry = asyncio.run(run())
    assert registry is not None
    assert registry.entry("C01").category == "chunking"


def test_missing_catalogue_keeps_api_up_and_preview_returns_503(tmp_path, monkeypatch, caplog):
    monkeypatch.chdir(tmp_path)
    settings = Settings(environment="test", techniques_catalogue_path=tmp_path / "missing.json")
    app = create_app(settings)
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id,), actor_id="test"
    )
    app.dependency_overrides[get_extraction_service] = lambda: object()
    with caplog.at_level("WARNING"), TestClient(app) as client:
        assert client.get("/health").status_code == 200
        response = client.post(
            f"/api/v1/projects/{SCOPE.project_id}/chunking:preview",
            json={"view_id": str(uuid.uuid4()), "strategies": [_strategy("fixed", "C01")]},
        )
    assert "technique_registry_unavailable" in caplog.text
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "technique_registry_unavailable"


def test_invalid_config_message_does_not_echo_input(tmp_path, request):
    env = _setup(tmp_path, request)
    view_id = _view(env, "A sentence.")
    response = _preview(env, view_id, [_strategy("fixed", "C01", {"chunk_size": "SECRET-VALUE"})])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_config"
    assert "SECRET-VALUE" not in response.text
