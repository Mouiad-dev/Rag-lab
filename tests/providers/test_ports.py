"""Ports, message validators and check_chat_request."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic import ValidationError
from rag_foundry_providers import (
    Capabilities,
    ChatChunk,
    ChatMessage,
    ChatModel,
    ChatRequest,
    ChatResult,
    EmbeddingModel,
    EmbeddingResult,
    MissingCapabilityError,
    ModelKind,
    ModelProfile,
    Operation,
    Reranker,
    RerankItem,
    RerankResult,
    TokenSource,
    ToolCall,
    ToolSpec,
    Usage,
    check_chat_request,
)
from rag_foundry_providers.budget import worst_case_chat_cost


def make_profile(**caps: bool | None) -> ModelProfile:
    return ModelProfile(id="p", provider="fake", model="m", kind=ModelKind.CHAT, capabilities=Capabilities(**caps))


def make_usage(op: Operation = Operation.CHAT) -> Usage:
    return Usage(
        profile_id="p",
        provider="fake",
        model="m",
        operation=op,
        input_tokens=1,
        output_tokens=1,
        token_source=TokenSource.ESTIMATED,
        latency_ms=0.0,
    )


MSG = (ChatMessage(role="user", content="hi"),)
TOOL = ToolSpec(name="t", description="d", parameters_schema={})
ALL_ON = make_profile(streaming=True, tool_calling=True, structured_output=True)


def caps_of(exc: pytest.ExceptionInfo[MissingCapabilityError]) -> set[str]:
    return {p.capability for p in exc.value.problems}


def test_pass_case() -> None:
    req = ChatRequest(messages=MSG, tools=(TOOL,), response_schema={"type": "object"})
    check_chat_request(ALL_ON, req, streaming=True)
    check_chat_request(make_profile(), ChatRequest(messages=MSG), streaming=False)


@pytest.mark.parametrize(
    ("request_kwargs", "streaming", "cap"),
    [
        ({"tools": (TOOL,)}, False, "tool_calling"),
        ({"response_schema": {}}, False, "structured_output"),
        ({}, True, "streaming"),
    ],
)
def test_single_missing_capability(request_kwargs: dict[str, Any], streaming: bool, cap: str) -> None:
    with pytest.raises(MissingCapabilityError) as exc:
        check_chat_request(make_profile(), ChatRequest(messages=MSG, **request_kwargs), streaming=streaming)
    assert caps_of(exc) == {cap}
    assert all(p.stage is None for p in exc.value.problems)


def test_tool_message_needs_tool_calling_capability() -> None:
    request = ChatRequest(messages=(ChatMessage(role="tool", content="result", tool_call_id="call_1"),))
    with pytest.raises(MissingCapabilityError) as exc:
        check_chat_request(make_profile(), request, streaming=False)
    assert caps_of(exc) == {"tool_calling"}


def test_tool_calls_increase_the_chat_cost_estimate() -> None:
    profile = make_profile(local=False).model_copy(update={"cost_per_mtok_in": 1, "cost_per_mtok_out": 1})
    plain = ChatRequest(messages=MSG, max_output_tokens=1)
    with_tool_call = ChatRequest(
        messages=(
            ChatMessage(
                role="assistant",
                content="",
                tool_calls=(ToolCall(id="call_1", name="lookup", arguments={"q": "x"}),),
            ),
        ),
        max_output_tokens=1,
    )
    assert worst_case_chat_cost(profile, with_tool_call, None) > worst_case_chat_cost(profile, plain, None)


def test_all_three_missing_reported_together() -> None:
    req = ChatRequest(messages=MSG, tools=(TOOL,), response_schema={})
    with pytest.raises(MissingCapabilityError) as exc:
        check_chat_request(make_profile(), req, streaming=True)
    assert caps_of(exc) == {"tool_calling", "structured_output", "streaming"}


def test_declared_false_versus_none() -> None:
    req = ChatRequest(messages=MSG)
    with pytest.raises(MissingCapabilityError) as none_exc:
        check_chat_request(make_profile(), req, streaming=True)
    with pytest.raises(MissingCapabilityError) as false_exc:
        check_chat_request(make_profile(streaming=False), req, streaming=True)
    assert none_exc.value.problems[0].declared is None
    assert false_exc.value.problems[0].declared is False


def test_message_validators_reject_bad_input() -> None:
    with pytest.raises(ValidationError):
        ChatMessage(role="robot", content="x")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        ChatMessage(role="user", content="x", extra=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        ChatRequest(messages=())
    with pytest.raises(ValidationError):
        ChatRequest(messages=MSG, max_output_tokens=0)
    with pytest.raises(ValidationError):
        ChatResult(text="x", finish_reason="weird", usage=make_usage())  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        ChatResult(text="x", finish_reason="stop")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        EmbeddingResult(vectors=((1.0, 2.0), (1.0,)), usage=make_usage(Operation.EMBED))
    with pytest.raises(ValidationError):
        RerankItem(index=-1, score=0.5)
    with pytest.raises(ValidationError):
        RerankResult(items=())  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        ToolCall(id="1", name="n")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        ChatMessage(role="user", content="x", tool_calls=(ToolCall(id="1", name="n", arguments={}),))
    with pytest.raises(ValidationError):
        ChatMessage(role="assistant", content="x", tool_call_id="1")


def test_valid_results_and_frozen() -> None:
    emb = EmbeddingResult(vectors=(), usage=make_usage(Operation.EMBED))
    assert emb.vectors == ()
    item = RerankItem(index=0, score=1.0)
    with pytest.raises(ValidationError):
        item.index = 2  # type: ignore[misc]
    assert ChatChunk(delta="a").usage is None


def test_default_tool_fields_do_not_change_message_serialization() -> None:
    assert ChatMessage(role="user", content="hi").model_dump(mode="json") == {"role": "user", "content": "hi"}


class StubChat:
    profile = ALL_ON

    async def complete(self, request: ChatRequest) -> ChatResult:
        return ChatResult(text="ok", finish_reason="stop", usage=make_usage())

    async def stream(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        yield ChatChunk(delta="ok", usage=make_usage(Operation.CHAT_STREAM), finish_reason="stop")


class NotAPort:
    pass


def test_stub_satisfies_protocol() -> None:
    assert isinstance(StubChat(), ChatModel)
    assert not isinstance(NotAPort(), ChatModel)
    assert not isinstance(StubChat(), EmbeddingModel)
    assert not isinstance(StubChat(), Reranker)


def test_chat_chunk_finish_reason_iff_usage() -> None:
    with pytest.raises(ValidationError):
        ChatChunk(delta="x", finish_reason="stop")
    with pytest.raises(ValidationError):
        ChatChunk(delta="x", usage=make_usage(Operation.CHAT_STREAM))
    final = ChatChunk(delta="", usage=make_usage(Operation.CHAT_STREAM), finish_reason="length")
    assert final.finish_reason == "length"
