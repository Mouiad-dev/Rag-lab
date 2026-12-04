"""An invalid structured reply that was billed keeps its usage and takes each feature's own invalid path."""

import asyncio
import hashlib

import pytest
from rag_foundry_chunking import LlmBoundaryChunker, LlmBoundaryConfig, PropositionChunker, PropositionConfig
from rag_foundry_chunking.model_based import InMemorySegmentationCache, ModelChunkContext
from rag_foundry_domain.errors import QueryTransformError
from rag_foundry_domain.prompts import PromptTemplate
from rag_foundry_evaluation.judge import JudgeItem, LlmJudge
from rag_foundry_indexing import SelfQuery, SelfQueryConfig
from rag_foundry_indexing.query_transform import call_json
from rag_foundry_indexing.self_query import FILTER_SCHEMA
from rag_foundry_providers.errors import ProviderCallError
from rag_foundry_providers.fake import FakeChatModel, ScriptedStructuredChat, fake_chat_profile
from rag_foundry_providers.messages import ChatMessage, ChatRequest, ChatResult
from rag_foundry_providers.structured import complete_structured_or_invalid
from rag_foundry_techniques import ChunkInput

BAD_SHAPE = {"wrong": "keys"}
BAD_JSON = "this is not json"


def _profile():
    base = fake_chat_profile()
    return base.model_copy(update={"capabilities": base.capabilities.model_copy(update={"structured_output": True})})


class Recording:
    """Delegates to a scripted structured chat and remembers the usage billed on invalid replies."""

    def __init__(self, responses):
        self.inner = ScriptedStructuredChat(_profile(), responses)
        self.profile = self.inner.profile
        self.billed = []

    async def complete(self, request):
        try:
            return await self.inner.complete(request)
        except ProviderCallError as exc:
            self.billed.append(exc.usage)
            raise


def _request():
    return ChatRequest(messages=(ChatMessage(role="user", content="hi"),))


def _usage():
    return asyncio.run(FakeChatModel(fake_chat_profile()).complete(_request())).usage


class _Raises:
    def __init__(self, error):
        self.error = error

    async def complete(self, request):
        raise self.error


def test_helper_returns_empty_result_with_exception_usage():
    usage = _usage()
    chat = _Raises(ProviderCallError("p", "invalid_structured_output", usage=usage))
    result = asyncio.run(complete_structured_or_invalid(chat, _request()))
    assert isinstance(result, ChatResult)
    assert (result.text, result.structured, result.finish_reason) == ("", None, "stop")
    assert result.usage == usage


def test_helper_reraises_without_usage_and_for_other_reasons():
    for error in (
        ProviderCallError("p", "invalid_structured_output", usage=None),
        ProviderCallError("p", "timeout", usage=_usage()),
    ):
        with pytest.raises(ProviderCallError) as caught:
            asyncio.run(complete_structured_or_invalid(_Raises(error), _request()))
        assert caught.value is error


def test_helper_passes_good_result_through():
    chat = FakeChatModel(fake_chat_profile())
    result = asyncio.run(complete_structured_or_invalid(chat, _request()))
    assert result.text and result.usage is not None


@pytest.mark.parametrize("bad", [BAD_SHAPE, BAD_JSON])
def test_call_json_raises_invalid_model_output_with_usage(bad):
    chat = Recording([bad])

    async def run():
        return await call_json(
            chat, system="s", payload={"q": 1}, schema=FILTER_SCHEMA, max_output_tokens=64, temperature=0.0
        )

    with pytest.raises(QueryTransformError, match="invalid_model_output") as caught:
        asyncio.run(run())
    assert caught.value.chat_result.usage == chat.billed[0]
    assert chat.billed[0] is not None


@pytest.mark.parametrize("bad", [BAD_SHAPE, BAD_JSON])
def test_self_query_no_filter_rejects_with_usage(bad):
    chat = Recording([bad])
    result = asyncio.run(SelfQuery(SelfQueryConfig(on_invalid="no_filter")).parse("q", choices=(), chat=chat))
    assert result.status == "rejected"
    assert result.reason == "invalid_model_output"
    assert result.filter is None
    assert result.usage == (chat.billed[0],)


def test_self_query_fail_raises():
    chat = Recording([BAD_SHAPE])
    with pytest.raises(QueryTransformError, match="invalid_model_output"):
        asyncio.run(SelfQuery(SelfQueryConfig(on_invalid="fail")).parse("q", choices=(), chat=chat))


@pytest.mark.parametrize("bad", [BAD_SHAPE, BAD_JSON])
def test_judge_marks_invalid_output_and_keeps_usage(bad):
    chat = Recording([bad])
    item = JudgeItem(
        item_id="i1", question="How many?", answer="15.", evidence=[{"marker": "S1", "text": "There are 17."}]
    )
    verdict = asyncio.run(LlmJudge().judge(item, chat=chat))
    assert verdict.status == "invalid_output"
    assert verdict.label is None
    assert verdict.usage == (chat.billed[0],)


def _template(identifier, purpose, text):
    family, version = identifier.rsplit("-v", 1)
    return PromptTemplate(
        id=identifier,
        family=family,
        version=int(version),
        purpose=purpose,
        system_text=text,
        content_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )


BOUNDARY_TEXT = " ".join(
    [f"The cat rests quietly number {i}." for i in range(4)]
    + [f"The market shifts rapidly number {i}." for i in range(4)]
)
PROPOSITION_TEXT = "The library opens at 9 am on weekdays. It does not open on Sundays."


@pytest.mark.parametrize("bad", [BAD_SHAPE, BAD_JSON])
def test_llm_boundaries_rejects_and_falls_back_with_usage(bad):
    chat = Recording([bad])
    ctx = ModelChunkContext(
        chat=chat,
        cache=InMemorySegmentationCache(),
        prompt=_template("chunk-boundaries-v1", "chunk-boundaries", "breaks and starts_with are required"),
        sample=0,
    )
    result = asyncio.run(LlmBoundaryChunker(LlmBoundaryConfig()).chunk_with_models(ChunkInput(text=BOUNDARY_TEXT), ctx))
    report = result.report
    assert report.model_calls == 1
    assert report.usage == (chat.billed[0],)
    assert len(report.rejections) == 1
    assert report.rejections[0].reason in ("invalid_json", "invalid_shape")
    assert report.fallback_calls == (0,)


@pytest.mark.parametrize("bad", [BAD_SHAPE, BAD_JSON])
def test_propositions_rejects_and_falls_back_with_usage(bad):
    chat = Recording([bad])
    ctx = ModelChunkContext(
        chat=chat,
        cache=InMemorySegmentationCache(),
        prompt=_template("propositions-v1", "propositions", "propositions quotes factual atomic support"),
        sample=0,
    )
    result = asyncio.run(
        PropositionChunker(PropositionConfig()).chunk_with_models(ChunkInput(text=PROPOSITION_TEXT), ctx)
    )
    report = result.report
    assert report.model_calls >= 1
    assert len(report.usage) == report.model_calls == len(chat.billed)
    assert report.usage[0] == chat.billed[0]
    assert report.rejections and all(r.reason in ("invalid_json", "invalid_shape") for r in report.rejections)
    assert list(report.fallback_calls) == [r.call_index for r in report.rejections]
