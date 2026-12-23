"""Accuracy tests through the handler that the worker entrypoint itself registers (no fake technique registry).

Only the edges are replaced: the database is the in-memory unit of work, the job engine only hands the registry
back, and the Ollama adapter is the lexical test embedder. No network and no model call.
"""

import asyncio
import hashlib
import json
import types
from contextlib import asynccontextmanager
from dataclasses import dataclass

import pytest
from _lexical_embedder import LexicalTestEmbedder
from rag_foundry_chunking import RecursiveChunker, RecursiveConfig
from rag_foundry_core.settings import Settings
from rag_foundry_domain.index_testing import InMemoryIndexRepository
from rag_foundry_domain.testing import make_scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_evaluation import EvalCase, EvalDataset, EvalDocument, RelevantSpan
from rag_foundry_evaluation.dataset import dataset_sha256, dump_dataset
from rag_foundry_indexing import IndexService
from rag_foundry_indexing.context_expansion import PayloadSourceReader
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_jobs.experiment_run import EXPERIMENT_RUN_JOB_TYPE, ExperimentRunJobPayload
from rag_foundry_jobs.ports import JobError
from rag_foundry_worker import main as main_module
from test_extraction_service import ingest, setup

QUOTE = "Employees receive twenty vacation days every year."
HANDBOOK = f"# Handbook\n\n{QUOTE}\n\nThe office kitchen closes at six in the evening.\n"
NEW_FILE = "# Secret merger\n\nThe parking garage opens at seven in the morning.\n"


@dataclass
class _Env:
    scope: object
    dataset: EvalDataset
    factory: InMemoryUnitOfWorkFactory
    embedder: LexicalTestEmbedder
    handler: object
    old_index_id: str
    new_index_id: str

    async def run(self, index_version_id, technique_id="R02"):
        payload = ExperimentRunJobPayload(
            dataset_id=self.dataset.dataset_id,
            dataset_version=self.dataset.dataset_version,
            dataset_sha256=dataset_sha256(self.dataset),
            index_version_id=index_version_id,
            technique_id=technique_id,
            technique_config={},
            requested_by="offline-test",
        )
        await self.handler.run(types.SimpleNamespace(scope=self.scope), payload)

    async def records(self):
        async with self.factory(read_only=True) as uow:
            rows = await uow.experiments.list_runs(self.scope, limit=10)
            return [await uow.experiments.get(self.scope, row.id) for row in rows]


def _dataset(text):
    start = text.index(QUOTE)
    return EvalDataset(
        format="rag-foundry.eval-dataset",
        format_version="1",
        dataset_id="handbook",
        dataset_version="1.0",
        description="small offline dataset",
        documents=(
            EvalDocument(doc_key="handbook", text_sha256=hashlib.sha256(text.encode()).hexdigest(), length=len(text)),
        ),
        cases=(
            EvalCase(
                case_id="vacation",
                question="How many vacation days do employees receive?",
                language="en",
                split="validation",
                answerable=True,
                relevant=(RelevantSpan(doc_key="handbook", start=start, end=start + len(QUOTE), grade=1, quote=QUOTE),),
            ),
        ),
    )


async def _worker_registry(monkeypatch, settings, factory, embedder):
    """Run the real `_serve` once and return the job registry it built."""
    captured = []

    @asynccontextmanager
    async def open_database(_url):
        yield types.SimpleNamespace(uow=factory)

    class Engine:
        async def run_worker(self, stop):
            stop.set()

    async def create_engine(_settings, _database, registry):
        captured.append(registry)
        return Engine()

    monkeypatch.setattr(main_module, "open_database", open_database)
    monkeypatch.setattr(main_module, "_create_engine", create_engine)
    monkeypatch.setattr(
        main_module, "default_adapter_registry", lambda: types.SimpleNamespace(build=lambda *_args: embedder)
    )
    await main_module._serve(settings, None)
    return captured[0]


async def _env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # outside a git checkout, like an installed worker
    scope = make_scope()
    objects = tmp_path / "objects"
    extraction, intake, _spy, store, docs, views, _scope = setup(objects, scope)
    view_ids, texts = [], []
    view_uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=views)
    anchors = AnchorService(store, view_uow, provider_namespace="test")
    source = PayloadSourceReader(store, view_uow)
    for name, body in (("handbook.md", HANDBOOK), ("merger.md", NEW_FILE)):
        doc_id, version_id = await ingest(intake, scope, body.encode(), name=name, media="text/markdown")
        view = (await extraction.extract(scope, doc_id, version_id)).view
        view_ids.append(view.id)
        texts.append((await source.view_source(scope, view.id)).text)
    factory = InMemoryUnitOfWorkFactory(documents=docs, extractions=views, indexes=InMemoryIndexRepository(views))
    embedder = LexicalTestEmbedder()
    service = IndexService(store, factory, anchors)
    chunker = RecursiveChunker(RecursiveConfig(chunk_size=80, chunk_overlap=0))
    old = await service.build(scope, (view_ids[0],), chunker, embedder)
    new = await service.build(scope, tuple(view_ids), chunker, embedder)
    embedder.calls.clear()

    dataset = _dataset(texts[0])
    folder = tmp_path / "sets" / scope.tenant_id / scope.project_id
    folder.mkdir(parents=True)
    (folder / "handbook.json").write_text(dump_dataset(dataset), encoding="utf-8")
    settings = Settings(
        database_url="postgresql+psycopg://worker:unused@localhost/jobs",
        object_store_root=objects,
        test_sets_dir=tmp_path / "sets",
    )
    registry = await _worker_registry(monkeypatch, settings, factory, embedder)
    handler = registry.get(EXPERIMENT_RUN_JOB_TYPE)
    return _Env(scope, dataset, factory, embedder, handler, old.id, new.id)


@pytest.mark.parametrize("technique_id", ["R02", "R03", "R06"])
def test_worker_runs_a_test_set_end_to_end(monkeypatch, tmp_path, technique_id):
    async def run():
        env = await _env(monkeypatch, tmp_path)
        await env.run(env.old_index_id, technique_id)
        (record,) = await env.records()
        assert [item.technique_id for item in record.techniques] == [technique_id]
        results = json.loads(record.results_json)
        (case,) = results["cases"]
        assert case["status"] == "ok" and case["hits"]
        summary = next(s for s in results["summaries"][technique_id] if s["group"] == "all")
        assert summary["n_errors"] == 0
        assert summary["hit_rate"]["5"] == 1.0

    asyncio.run(run())


def test_file_added_after_the_test_set_stops_before_the_run_with_its_own_code(monkeypatch, tmp_path):
    async def run():
        env = await _env(monkeypatch, tmp_path)
        with pytest.raises(JobError) as info:
            await env.run(env.new_index_id)
        assert info.value.code == "test_set_incomplete"
        assert info.value.retryable is False
        assert str(info.value) == "test_set_incomplete"  # no file name, view id or text
        assert env.embedder.calls == []
        assert await env.records() == []

    asyncio.run(run())
