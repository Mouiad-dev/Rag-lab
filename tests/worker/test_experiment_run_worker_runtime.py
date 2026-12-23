"""Accuracy tests through the handler that the worker entrypoint itself registers (no fake technique registry).

Only the edges are replaced: the database is the in-memory unit of work, the job engine only hands the registry
back, and the Ollama adapters are the lexical test embedder and a scripted chat model. No network and no real model.
"""

import asyncio
import hashlib
import json
import re
import types
from contextlib import asynccontextmanager
from dataclasses import dataclass

import pytest
from _lexical_embedder import LexicalTestEmbedder
from _scripted_chat import ScriptedChatModel
from _templates import seeded_prompt_store
from rag_foundry_api.accuracy import summarize_record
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
from rag_foundry_providers.errors import (
    ProviderCallError,
    ProviderUnavailableError,
    UnboundedCostError,
    UnsupportedRequestError,
)
from rag_foundry_worker import main as main_module
from rag_foundry_worker.experiment_answers import is_outage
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
    chat: ScriptedChatModel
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
            EvalCase(
                case_id="salary",
                question="What salary do new employees receive every year?",
                language="en",
                split="validation",
                answerable=False,
                relevant=(),
            ),
        ),
    )


def _reply(request):
    """The answer model quotes the vacation rule and declines the salary question; the judge finds it backed."""
    system, user = (message.content for message in request.messages[:2])
    if system.startswith("You grade whether an answer"):
        return json.dumps({"label": "supported", "reason": "stated"}), "stop"
    marker = re.search(rf"<<<EVIDENCE (S\d+) [0-9a-f]+>>>\n[^<]*{re.escape(QUOTE)}", user)
    return ("INSUFFICIENT_EVIDENCE" if "salary" in user or marker is None else f"{QUOTE} [{marker[1]}]"), "stop"


async def _worker_registry(monkeypatch, settings, factory, embedder, chat):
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

    def build(profile, _endpoint):
        return chat if str(profile.kind) == "chat" else embedder

    monkeypatch.setattr(main_module, "default_adapter_registry", lambda: types.SimpleNamespace(build=build))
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
    factory = InMemoryUnitOfWorkFactory(
        documents=docs, extractions=views, indexes=InMemoryIndexRepository(views), prompts=seeded_prompt_store()
    )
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
    # The test embedder has no answer floor of its own.
    profile = embedder.profile
    floor = f"{profile.provider}/{profile.model}/{profile.capabilities.embedding_dim}"
    config = tmp_path / "runtime.json"
    config.write_text(json.dumps({"schema_version": 1, "answer": {"min_scores": {floor: 0.0}}}), encoding="utf-8")
    settings = Settings(
        runtime_config_path=config,
        database_url="postgresql+psycopg://localhost/jobs",
        object_store_root=objects,
        test_sets_dir=tmp_path / "sets",
    )
    chat = ScriptedChatModel(_reply)
    registry = await _worker_registry(monkeypatch, settings, factory, embedder, chat)
    handler = registry.get(EXPERIMENT_RUN_JOB_TYPE)
    return _Env(scope, dataset, factory, embedder, chat, handler, old.id, new.id)


@pytest.mark.parametrize("technique_id", ["R02", "R03", "R06"])
def test_worker_runs_a_test_set_end_to_end(monkeypatch, tmp_path, technique_id):
    async def run():
        env = await _env(monkeypatch, tmp_path)
        await env.run(env.old_index_id, technique_id)
        (record,) = await env.records()
        assert [item.technique_id for item in record.techniques] == [technique_id]
        results = json.loads(record.results_json)
        case = next(row for row in results["cases"] if row["case_id"] == "vacation")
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


def test_worker_asks_each_question_and_checks_the_answers(monkeypatch, tmp_path):
    async def run():
        env = await _env(monkeypatch, tmp_path)
        await env.run(env.old_index_id)
        (record,) = await env.records()
        checks = json.loads(record.results_json)["answers"]
        rows = {row["case_id"]: row for row in checks["rows"]}
        assert rows["vacation"] | {"answer_ms": 0} == {
            "case_id": "vacation",
            "split": "validation",
            "answerable": True,
            "status": "answered",
            "error": None,
            "reason": None,
            "citations": 1,
            "citations_right": 1,
            "support": "supported",
            "answer_ms": 0,
        }
        assert rows["salary"]["status"] == "abstained" and rows["salary"]["support"] is None
        assert rows["salary"]["reason"] == "model_declined"
        assert QUOTE not in record.results_json and "salary do" not in record.results_json
        view = summarize_record(json.loads(record.results_json))
        assert (view["faithfulness"], view["citation_accuracy"], view["abstention_correctness"]) == (1.0, 1.0, 1.0)
        assert view["end_to_end_ms"] is not None
        # Test questions are not a person's questions: nothing in the cost history.
        async with env.factory(read_only=True) as uow:
            usage = await uow.run_usage.cap_spent(env.scope, since=record.recorded_at.replace(year=2000))
        assert usage == 0 and env.factory.run_usage._rows == {}

    asyncio.run(run())


def test_chat_model_outage_fails_the_test_so_it_can_be_tried_again(monkeypatch, tmp_path):
    async def run():
        env = await _env(monkeypatch, tmp_path)

        def down(_request):
            raise ProviderCallError("local-chat", "server_error")

        env.chat.responder = down
        with pytest.raises(JobError) as info:
            await env.run(env.old_index_id)
        assert (info.value.code, info.value.retryable) == ("provider_unavailable", True)
        assert await env.records() == []

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["timeout", "bad_response", "input_too_long"])
@pytest.mark.parametrize("fails", ["answer", "check"])
def test_one_failed_model_reply_keeps_the_test_and_its_search_scores(monkeypatch, tmp_path, fails, reason):
    async def run():
        env = await _env(monkeypatch, tmp_path)

        def respond(request):
            judging = request.messages[0].content.startswith("You grade whether an answer")
            if (fails == "check") == judging and "salary" not in request.messages[1].content:
                raise ProviderCallError("local-chat", reason)
            return _reply(request)

        env.chat.responder = respond
        await env.run(env.old_index_id)
        (record,) = await env.records()
        results = json.loads(record.results_json)
        assert next(s for s in results["summaries"]["R02"] if s["group"] == "all")["hit_rate"]["5"] == 1.0
        rows = {row["case_id"]: row for row in results["answers"]["rows"]}
        if fails == "answer":
            assert (rows["vacation"]["status"], rows["vacation"]["error"]) == ("error", f"ProviderCallError:{reason}")
        else:
            assert (rows["vacation"]["status"], rows["vacation"]["support"]) == ("answered", "not_judged")
        assert rows["salary"]["status"] == "abstained"
        assert summarize_record(results)["faithfulness"] is None

    asyncio.run(run())


def test_an_invented_answer_without_a_source_is_not_counted_as_i_dont_know(monkeypatch, tmp_path):
    async def run():
        env = await _env(monkeypatch, tmp_path)
        env.chat.responder = lambda request: (
            ("New employees receive 900 per month.", "stop")
            if "salary" in request.messages[1].content
            else _reply(request)
        )
        await env.run(env.old_index_id, "R03")
        (record,) = await env.records()
        results = json.loads(record.results_json)
        row = next(r for r in results["answers"]["rows"] if r["case_id"] == "salary")
        assert (row["status"], row["reason"]) == ("withheld", "uncited_answer")
        view = summarize_record(results)
        assert view["abstention_correctness"] == 0.0
        assert [(r.case_id, r.verdict) for r in view["review"]] == [("salary", "withheld")]
        # The search part used words; the answers always search by meaning, and the view says so.
        assert (view["techniques"][0].technique_id, view["answers"].technique_id) == ("R03", "R02")

    asyncio.run(run())


@pytest.mark.parametrize(
    ("exc", "outage"),
    [
        (ProviderCallError("p", "connection"), True),
        (ProviderCallError("p", "overloaded"), True),
        (ProviderCallError("p", "model_not_found"), True),
        (ProviderUnavailableError("p"), True),
        (ProviderCallError("p", "timeout"), False),
        (ProviderCallError("p", "refused"), False),
        (UnsupportedRequestError("x"), False),
        (UnboundedCostError("p", "rate"), False),
        (ValueError("x"), False),
    ],
)
def test_only_a_missing_model_server_or_model_is_an_outage(exc, outage):
    assert is_outage(exc) is outage
