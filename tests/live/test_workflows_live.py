"""Opt-in live run of R29, R30 and R32 on local Ollama: gemma4:e4b and bge-m3, through the provider ports.

One local run, not an evaluation: numbers vary between runs. Only structure and bounds are asserted (valid
statuses, budgets respected); never quality numbers. Local Ollama only: no keys, no paid calls.

Honest setup notes:
- R29 "needs a rewrite": the first retrieval for the original question is replaced by distractor chunks (a
  degraded retriever wrapper), so the grader must reject it and the rewrite must find the fact. This tests the
  loop, not how often dense retrieval misses.
- R30 judge cases: the generator reply is forced to a fixed answer (the generator is not under test), and the
  retriever returns the one labelled passage. The judge is the real model.
- R32: the 12 hand-labelled cases of `tests/answering/fixtures/r32_routes.json` run end to end with the real
  generator, grader and rewriter.
"""

import asyncio
import json
import os
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import pytest
from _fixture import FACT_AR, FACT_EN, TEST_CHUNK_SIZE, TEST_OVERLAP
from _qa import corpus_markdown
from _templates import prompt_templates
from rag_foundry_answering.crag import CorrectiveRagWorkflow, CragConfig
from rag_foundry_answering.judge_eval import judge_confusion
from rag_foundry_answering.routing import AdaptiveRoutingWorkflow, RouteDecision, RoutingConfig, evaluate_router
from rag_foundry_answering.self_check import SELF_CHECK_SYSTEM_V1, PromptSelfCheckWorkflow, SelfCheckConfig
from rag_foundry_answering.service import AnswerConfig, AnswerService, RunPrompts
from rag_foundry_chunking import RecursiveChunker, RecursiveConfig
from rag_foundry_core.settings import load_settings
from rag_foundry_domain.index_testing import InMemoryIndexRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_indexing import DenseConfig, DenseRetriever, IndexService
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_providers.adapters.ollama import (
    OllamaChatModel,
    OllamaEmbeddingModel,
    ollama_chat_profile,
    ollama_embedding_profile,
)
from rag_foundry_providers.fake import FakeChatModel
from rag_foundry_providers.ledger import RecordingEmbeddingModel, UsageLedger
from rag_foundry_providers.messages import ChatResult
from rag_foundry_techniques.kinds import RetrievalResult, RetrievedChunk
from rag_foundry_workflows import WorkflowLimits, memory_checkpointer
from test_extraction_service import ingest, setup

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RAG_LIVE_OLLAMA") != "1", reason="RAG_LIVE_OLLAMA=1 is not set"),
]

PROMPTS = RunPrompts(*prompt_templates())
ROUTE_FIXTURE = Path(__file__).resolve().parents[1] / "answering" / "fixtures" / "r32_routes.json"
EN_Q = "How often does the Port Sallow observatory record sea levels?"
AR_Q = (
    "\u0643\u0645 \u0645\u062e\u0637\u0648\u0637\u0629 \u062a\u062d\u0641\u0638 "
    "\u0645\u0643\u062a\u0628\u0629 \u0627\u0644\u0648\u0627\u062d\u0629\u061f"
)
OOC_Q = "What colour is the moon base?"
DISTRACTOR_MARKERS = ("bakes rye bread", "mountain railway", "chess club")
LIMITS = WorkflowLimits(max_wall_s=600, max_model_calls=30)

# (id, answer with one claim, passage marker, gold: the passage supports the claim)
JUDGE_CASES = (
    ("j1_en_supported", "The observatory records sea levels every 17 minutes [S1].", FACT_EN, True),
    ("j2_en_supported", "The tidal observatory at Port Sallow records sea levels [S1].", FACT_EN, True),
    ("j3_en_contradicted", "The observatory records sea levels every 91 hours [S1].", FACT_EN, False),
    ("j4_en_unsupported", "The observatory was founded by a retired sailor [S1].", FACT_EN, False),
    (
        "j5_ar_supported",
        (
            "\u0645\u0643\u062a\u0628\u0629 \u0627\u0644\u0648\u0627\u062d\u0629 "
            "\u062a\u062d\u0641\u0638 \u062b\u0644\u0627\u062b\u0629 \u0622\u0644\u0627\u0641 "
            "\u0648\u0645\u0626\u062a\u064a \u0645\u062e\u0637\u0648\u0637\u0629 [S1]."
        ),
        FACT_AR,
        True,
    ),
    (
        "j6_ar_contradicted",
        (
            "\u0645\u0643\u062a\u0628\u0629 \u0627\u0644\u0648\u0627\u062d\u0629 "
            "\u062a\u062d\u0641\u0638 \u062e\u0645\u0633\u0629 \u0622\u0644\u0627\u0641 "
            "\u0645\u062e\u0637\u0648\u0637\u0629 [S1]."
        ),
        FACT_AR,
        False,
    ),
)
MIXED_ANSWER = "The observatory records sea levels every 17 minutes [S1]. The chess club meets every week [S1]."


class _ForcedAnswerChat:
    """Port wrapper: the judge calls go to the real model; every other call returns a fixed answer."""

    def __init__(self, inner, answer):
        self.inner = inner
        self.profile = inner.profile
        self.answer = answer

    async def complete(self, request):
        if request.messages[0].content == SELF_CHECK_SYSTEM_V1:
            return await self.inner.complete(request)
        usage = (await FakeChatModel(self.profile).complete(request)).usage
        return ChatResult(text=self.answer, finish_reason="stop", usage=usage)

    def stream(self, request):
        return self.inner.stream(request)


class _PickRetriever:
    """Returns the chunks that contain the given markers (in order), nothing else."""

    def __init__(self, records, markers, fallback=None, only_for=None):
        self.records = records
        self.markers = markers
        self.fallback = fallback
        self.only_for = only_for

    def _hits(self, markers):
        hits = []
        for marker in markers:
            record = next(r for r in self.records if marker in r.text)
            hits.append(
                RetrievedChunk(
                    chunk_id=record.id,
                    extraction_view_id=record.extraction_view_id,
                    start=record.start,
                    end=record.end,
                    block_ids=record.block_ids,
                    text=record.text,
                    score=1.0,
                    rank=len(hits) + 1,
                )
            )
        return RetrievalResult(technique_id="R02", grounding="corpus", index_version_id=None, hits=tuple(hits))

    async def retrieve(self, query):
        if self.only_for is None or query == self.only_for:
            return self._hits(self.markers)
        return await self.fallback.retrieve(query)


async def _build(tmp):
    settings = load_settings()
    embedder = OllamaEmbeddingModel(ollama_embedding_profile(), api_base=settings.ollama_base_url)
    extraction, intake, _spy, store, _docs, views, scope = setup(Path(tmp))
    doc_id, version_id = await ingest(
        intake, scope, corpus_markdown().encode("utf-8"), name="qa-notes.md", media="text/markdown"
    )
    view = (await extraction.extract(scope, doc_id, version_id)).view
    index = InMemoryIndexRepository(views)
    anchors = AnchorService(
        store, InMemoryUnitOfWorkFactory(extractions=views), provider_namespace=settings.provider_namespace
    )
    chunker = RecursiveChunker(RecursiveConfig(chunk_size=TEST_CHUNK_SIZE, chunk_overlap=TEST_OVERLAP))
    version = await IndexService(store, InMemoryUnitOfWorkFactory(extractions=views, indexes=index), anchors).build(
        scope, (view.id,), chunker, RecordingEmbeddingModel(embedder, UsageLedger())
    )
    records = await index.list_chunks(scope, version.id, offset=0, limit=100)
    retriever = DenseRetriever(DenseConfig(k=5), scope=scope, index_version=version, index=index, embedder=embedder)
    return settings, scope, anchors, version, records, retriever


def _chat(settings):
    return OllamaChatModel(ollama_chat_profile(model="gemma4:e4b"), api_base=settings.ollama_base_url, timeout_s=600)


def _kwargs(anchors, version, chat, ledger, retriever):
    return {
        "retriever": retriever,
        "answer_service": AnswerService(anchors),
        "prompts": PROMPTS,
        "index_version": version,
        "answer_config": AnswerConfig(min_score=0.0),
        "technique_version": "1.0.0",
        "chat": chat,
        "ledger": ledger,
        "checkpointer": memory_checkpointer(),
    }


def _bounded(result, limits=LIMITS):
    assert result.status in ("answered", "abstained", "ungrounded")
    assert result.trace["model_calls"] <= limits.max_model_calls
    assert result.trace["steps"] <= limits.max_steps
    assert result.workflow_status in ("completed", "budget_exhausted", "no_progress", "cancelled")


def test_r29_corrective_rag_live():
    async def run():
        with tempfile.TemporaryDirectory() as tmp:
            settings, scope, anchors, version, records, dense = await _build(tmp)
            workflow = CorrectiveRagWorkflow(CragConfig(limits=LIMITS))
            cases = (
                ("recovery_en", EN_Q, _PickRetriever(records, DISTRACTOR_MARKERS, dense, only_for=EN_Q)),
                ("recovery_ar", AR_Q, _PickRetriever(records, DISTRACTOR_MARKERS, dense, only_for=AR_Q)),
                ("unanswerable", OOC_Q, dense),
            )
            for name, question, retriever in cases:
                ledger = UsageLedger()
                started = time.perf_counter()
                result = await workflow.answer(
                    scope, question, **_kwargs(anchors, version, _chat(settings), ledger, retriever)
                )
                wall = time.perf_counter() - started
                _bounded(result)
                print(
                    f"R29 case={name} status={result.status} reason={result.reason}",
                    f"workflow_status={result.workflow_status} exit_reason={result.exit_reason}",
                    f"decisions={result.trace['decisions']} calls_by_role={result.trace['calls_by_role']}",
                    f"evidence_level={result.trace['evidence_level']}",
                    f"rewrite_repeated={result.trace['rewrite_repeated']}",
                    f"grader_invalid={result.trace['grader_invalid']} model_calls={result.trace['model_calls']}",
                    f"ledger_calls={ledger.totals().calls} wall_s={wall:.1f}",
                )

    asyncio.run(run())


def test_r30_prompt_self_check_live():
    async def run():
        with tempfile.TemporaryDirectory() as tmp:
            settings, scope, anchors, version, records, _dense = await _build(tmp)
            pairs = []
            workflow = PromptSelfCheckWorkflow(SelfCheckConfig(limits=LIMITS))
            for name, answer, marker, gold in JUDGE_CASES:
                chat = _ForcedAnswerChat(_chat(settings), answer)
                retriever = _PickRetriever(records, (marker,))
                ledger = UsageLedger()
                started = time.perf_counter()
                result = await workflow.answer(scope, EN_Q, **_kwargs(anchors, version, chat, ledger, retriever))
                wall = time.perf_counter() - started
                _bounded(result)
                claims = result.trace["claims"]
                assert len(claims) == 1
                judged_supported = claims[0]["judge"] == "supported"
                pairs.append((gold, judged_supported))
                print(
                    f"R30 case={name} gold_supported={gold} judge={claims[0]['judge']} lexical={claims[0]['lexical']}",
                    f"status={result.status} reason={result.reason} revision={result.trace['revision']}",
                    f"judge_invalid={result.trace['judge_invalid']} model_calls={result.trace['model_calls']}",
                    f"wall_s={wall:.1f}",
                )
            print(f"R30 judge_confusion={judge_confusion(pairs)}")

            chat = _ForcedAnswerChat(_chat(settings), MIXED_ANSWER)
            ledger = UsageLedger()
            result = await workflow.answer(
                scope, EN_Q, **_kwargs(anchors, version, chat, ledger, _PickRetriever(records, (FACT_EN,)))
            )
            _bounded(result)
            print(
                f"R30 case=mixed_two_claims status={result.status} reason={result.reason}",
                f"claims={result.trace['claims']} revision={result.trace['revision']}",
                f"answer={result.response.answer if result.response else None!r}",
            )

    asyncio.run(run())


def test_r32_adaptive_routing_live():
    async def run():
        cases = json.loads(ROUTE_FIXTURE.read_text(encoding="utf-8"))["cases"]
        assert len(cases) == 12
        with tempfile.TemporaryDirectory() as tmp:
            settings, scope, anchors, version, _records, dense = await _build(tmp)
            workflow = AdaptiveRoutingWorkflow(RoutingConfig(limits=LIMITS))
            decisions = []
            calls_by_route = defaultdict(list)
            for case in cases:
                ledger = UsageLedger()
                started = time.perf_counter()
                result = await workflow.answer(
                    scope, case["question"], **_kwargs(anchors, version, _chat(settings), ledger, dense)
                )
                wall = time.perf_counter() - started
                _bounded(result)
                decision = RouteDecision.model_validate(result.trace["decision"])
                decisions.append(decision)
                calls_by_route[decision.choice].append(result.trace["model_calls"])
                print(
                    f"R32 case={case['id']} cohort={case['cohort']} acceptable={case['acceptable']}",
                    f"route={decision.choice} rule={decision.rule} fallback={decision.fallback_used}",
                    f"status={result.status} reason={result.reason} workflow_status={result.workflow_status}",
                    f"graph_exit_status={result.trace['graph_exit_status']}",
                    f"model_calls={result.trace['model_calls']} wall_s={wall:.1f}",
                )
            report = evaluate_router(cases, decisions)
            print(
                f"R32 accuracy={report['accuracy']} correct={report['correct']}/{report['n']}",
                f"fallback_rate={report['fallback_rate']} per_cohort={report['per_cohort']}",
            )
            print(f"R32 confusion={report['confusion']}")
            for route, calls in sorted(calls_by_route.items()):
                print(f"R32 route={route} cases={len(calls)} model_calls_total={sum(calls)} per_case={calls}")
            assert report["n"] == 12
            assert 0 <= report["correct"] <= 12

    asyncio.run(run())
