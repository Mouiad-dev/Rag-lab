import asyncio

import pytest
from _fixture import MARKDOWN
from _lexical_embedder import LexicalTestEmbedder
from pydantic import ValidationError
from rag_foundry_chunking import RecursiveChunker, RecursiveConfig
from rag_foundry_domain.errors import IntakeError
from rag_foundry_domain.index_testing import InMemoryIndexRepository
from rag_foundry_domain.indexing import IndexState
from rag_foundry_domain.testing import make_scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_indexing import IndexService
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_jobs.index_build import (
    INDEX_BUILD_JOB_TYPE,
    IndexBuildJobPayload,
    index_build_idempotency_key,
    index_views_idempotency_key,
)
from rag_foundry_jobs.ports import JobError
from rag_foundry_providers.errors import ProviderError
from rag_foundry_worker.index_build_job import IndexBuildJobHandler, IndexBuildRuntime
from test_extraction_service import ingest, setup


class Ctx:
    def __init__(self, scope):
        self.scope = scope


class NonLocalEmbedder(LexicalTestEmbedder):
    def __init__(self):
        super().__init__()
        caps = self.profile.capabilities.model_copy(update={"local": False})
        self.profile = self.profile.model_copy(update={"capabilities": caps})


async def _env(tmp_path, embedder):
    scope = make_scope()
    extraction, intake, _spy, store, _docs, views, _scope = setup(tmp_path, scope)
    doc_id, version_id = await ingest(intake, scope, MARKDOWN.encode("utf-8"), name="n.md", media="text/markdown")
    view = (await extraction.extract(scope, doc_id, version_id)).view
    index = InMemoryIndexRepository(views)
    factory = InMemoryUnitOfWorkFactory(extractions=views, indexes=index)
    anchors = AnchorService(store, InMemoryUnitOfWorkFactory(extractions=views), provider_namespace="test")
    service = IndexService(store, factory, anchors)
    old = await service.build(
        scope, (view.id,), RecursiveChunker(RecursiveConfig(chunk_size=400, chunk_overlap=40)), LexicalTestEmbedder()
    )
    runtime = IndexBuildRuntime(factory, service, embedder)

    async def runtime_factory(_ctx):
        return runtime

    return scope, view, index, service, old, IndexBuildJobHandler(runtime_factory)


def test_contract():
    assert INDEX_BUILD_JOB_TYPE == "index.build"
    assert index_build_idempotency_key("s1", 300, 50) == "index:s1:c05:300:50"
    assert index_build_idempotency_key("s1", 300, 50) == index_build_idempotency_key("s1", 300, 50)
    assert IndexBuildJobHandler.timeout_s == 1800
    assert IndexBuildJobHandler.needs_sandbox is None


@pytest.mark.parametrize(
    "values",
    [
        {"chunk_size": 400, "chunk_overlap": 101},
        {"chunk_size": 400.0, "chunk_overlap": 0},
        {"chunk_size": 31, "chunk_overlap": 0},
        {"chunk_size": 8001, "chunk_overlap": 0},
        {"chunk_size": 400, "chunk_overlap": -1},
        {"chunk_size": 400, "chunk_overlap": 0, "extra": 1},
    ],
)
def test_payload_rejects_bad_values(values):
    with pytest.raises(ValidationError):
        IndexBuildJobPayload(source_index_version_id="v1", **values)
    IndexBuildJobPayload(source_index_version_id="v1", chunk_size=400, chunk_overlap=100)


def test_builds_new_ready_version_with_pinned_chunk_size(tmp_path):
    async def run():
        embedder = LexicalTestEmbedder()
        scope, view, index, service, old, handler = await _env(tmp_path, embedder)
        old_chunks = await index.list_chunks(scope, old.id)
        payload = IndexBuildJobPayload(source_index_version_id=old.id, chunk_size=200, chunk_overlap=20)
        await handler.run(Ctx(scope), payload)
        versions = [v for v in await index.list_index_versions(scope) if v.id != old.id]
        assert len(versions) == 1
        new = versions[0]
        assert new.state == IndexState.READY
        assert new.extraction_view_ids == old.extraction_view_ids == (view.id,)
        assert '"chunk_size":200' in new.chunker_config_json
        chunks = await index.list_chunks(scope, new.id)
        assert chunks and all(len(row.text) <= 200 for row in chunks)
        assert len(chunks) > len(old_chunks)
        assert all(row.extraction_view_id == view.id for row in chunks)
        inspected = await service.inspect_chunks(scope, new.id)
        assert all(
            row.anchors and all(a.source.extraction_view_id == view.id for a in row.anchors) for row in inspected
        )
        again = await index.list_chunks(scope, old.id)
        assert [r.text for r in again] == [r.text for r in old_chunks]

    asyncio.run(run())


def test_payload_needs_exactly_one_input():
    pair = {"chunk_size": 400, "chunk_overlap": 0}
    assert IndexBuildJobPayload(extraction_view_ids=["a", "b"], **pair).source_index_version_id is None
    for values in (
        {},
        {"source_index_version_id": "v1", "extraction_view_ids": ["a"]},
        {"extraction_view_ids": []},
        {"extraction_view_ids": ["a", "a"]},
        {"extraction_view_ids": [f"v{i}" for i in range(101)]},
    ):
        with pytest.raises(ValidationError):
            IndexBuildJobPayload(**values, **pair)


def test_views_key_ignores_order_and_changes_with_every_part():
    base = index_views_idempotency_key(["a", "b"], "k", 400, 40, 0)
    assert base == index_views_idempotency_key(["b", "a"], "k", 400, 40, 0)
    assert len(base) <= 200
    others = {
        index_views_idempotency_key(["a"], "k", 400, 40, 0),
        index_views_idempotency_key(["a", "b"], "other", 400, 40, 0),
        index_views_idempotency_key(["a", "b"], "k", 300, 40, 0),
        index_views_idempotency_key(["a", "b"], "k", 400, 20, 0),
        index_views_idempotency_key(["a", "b"], "k", 400, 40, 1),
    }
    assert len(others) == 5 and base not in others


def test_builds_from_named_views_and_rechecks_scope(tmp_path):
    async def run():
        scope, view, index, _service, old, handler = await _env(tmp_path, LexicalTestEmbedder())
        payload = IndexBuildJobPayload(extraction_view_ids=[view.id], chunk_size=200, chunk_overlap=20)
        with pytest.raises(JobError) as info:
            await handler.run(Ctx(make_scope()), payload)
        assert (info.value.code, info.value.retryable) == ("index_source_not_found", False)
        assert len(await index.list_index_versions(scope)) == 1
        await handler.run(Ctx(scope), payload)
        (new,) = [v for v in await index.list_index_versions(scope) if v.id != old.id]
        assert new.state == IndexState.READY and new.extraction_view_ids == (view.id,)
        assert new.planned_chunk_count == new.chunk_count > 0

    asyncio.run(run())


def test_unknown_source_in_other_project(tmp_path):
    async def run():
        scope, _view, _index, _service, old, handler = await _env(tmp_path, LexicalTestEmbedder())
        other = make_scope()
        assert other != scope
        payload = IndexBuildJobPayload(source_index_version_id=old.id, chunk_size=200, chunk_overlap=0)
        with pytest.raises(JobError) as info:
            await handler.run(Ctx(other), payload)
        assert info.value.code == "index_source_not_found"
        assert info.value.retryable is False

    asyncio.run(run())


def test_non_local_embedder_refused_before_embedding(tmp_path):
    async def run():
        embedder = NonLocalEmbedder()
        scope, _view, index, _service, old, handler = await _env(tmp_path, embedder)
        payload = IndexBuildJobPayload(source_index_version_id=old.id, chunk_size=200, chunk_overlap=0)
        with pytest.raises(JobError) as info:
            await handler.run(Ctx(scope), payload)
        assert info.value.code == "non_local_model"
        assert info.value.retryable is False
        assert embedder.calls == []
        assert len(await index.list_index_versions(scope)) == 1

    asyncio.run(run())


class RaisingEmbedder(LexicalTestEmbedder):
    def __init__(self, exc):
        super().__init__()
        self.exc = exc

    async def embed(self, texts, *, input_type="document"):
        raise self.exc


def _failing(tmp_path, exc):
    async def run():
        scope, _view, _index, _service, old, handler = await _env(tmp_path, RaisingEmbedder(exc))
        payload = IndexBuildJobPayload(source_index_version_id=old.id, chunk_size=200, chunk_overlap=0)
        with pytest.raises(JobError) as info:
            await handler.run(Ctx(scope), payload)
        return info.value

    return asyncio.run(run())


def test_provider_error_is_retryable_without_raw_text(tmp_path):
    err = _failing(tmp_path, ProviderError("secret-detail http://internal:11434"))
    assert err.code == "provider_unavailable"
    assert err.retryable is True
    assert "secret-detail" not in str(err) and "internal" not in str(err)


def test_unregistered_intake_code_maps_to_index_build_failed(tmp_path):
    err = _failing(tmp_path, IntakeError("weird_unlisted_code", "secret-detail path C:/x"))
    assert err.code == "index_build_failed"
    assert err.retryable is False
    assert "secret-detail" not in str(err) and "weird" not in str(err)
