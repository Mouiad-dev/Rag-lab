"""OllamaChatModel against httpx.MockTransport with api.md-shaped JSON and NDJSON (no network)."""

import asyncio
import json
from contextlib import aclosing
from decimal import Decimal

import httpx
import pytest
from rag_foundry_providers import TokenSource
from rag_foundry_providers.adapters.ollama import OllamaChatModel, ollama_chat_profile, ollama_model_capabilities
from rag_foundry_providers.contract_checks import CHAT_CHECKS, DETERMINISTIC_CHAT_CHECKS
from rag_foundry_providers.errors import (
    MissingCapabilityError,
    ProviderCallError,
    ProviderError,
    UnsupportedRequestError,
)
from rag_foundry_providers.ledger import UsageLedger
from rag_foundry_providers.messages import ChatMessage, ChatRequest, ToolCall, ToolSpec
from rag_foundry_providers.usage import Operation

ARABIC = "مرحبا بالعالم"


def _req(text: str = "hello", **kw) -> ChatRequest:
    return ChatRequest(messages=(ChatMessage(role="user", content=text),), **kw)


def _model(handler, **kw) -> OllamaChatModel:
    return OllamaChatModel(
        ollama_chat_profile(), api_base="http://localhost:11434", transport=httpx.MockTransport(handler), **kw
    )


def _final(extra: dict | None = None, content: str = "") -> dict:
    body = {
        "model": "gemma4:e4b",
        "message": {"role": "assistant", "content": content},
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 26,
        "eval_count": 3,
    }
    body.update(extra or {})
    return body


def _nd(*objs: dict) -> bytes:
    return ("\n".join(json.dumps(o, ensure_ascii=False) for o in objs) + "\n").encode()


def _chunk(text: str) -> dict:
    return {"model": "gemma4:e4b", "message": {"role": "assistant", "content": text}, "done": False}


def _ok(handler_log: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if handler_log is not None:
            handler_log.append(request)
        body = json.loads(request.content)
        if body["stream"]:
            return httpx.Response(200, content=_nd(_chunk("Hello"), _chunk(" world"), _final()))
        return httpx.Response(200, json=_final(content="Hello world"))

    return handler


@pytest.mark.parametrize(
    "check", CHAT_CHECKS + DETERMINISTIC_CHAT_CHECKS, ids=[c.__name__ for c in CHAT_CHECKS + DETERMINISTIC_CHAT_CHECKS]
)
def test_chat_contract(check) -> None:
    asyncio.run(check(_model(_ok())))


def test_profile_defaults() -> None:
    caps = ollama_chat_profile().capabilities
    assert caps.context_window == 8192 and caps.streaming is True and caps.local is True
    assert (caps.tool_calling, caps.structured_output, caps.vision) == (False, False, False)
    assert ollama_chat_profile(tool_calling=True).capabilities.tool_calling is True


@pytest.mark.parametrize("stream", [False, True])
def test_request_body(stream: bool) -> None:
    seen: list[httpx.Request] = []
    model = _model(_ok(seen), timeout_s=12.5)
    if stream:

        async def go() -> None:
            async for _ in model.stream(_req()):
                pass

        asyncio.run(go())
    else:
        asyncio.run(model.complete(_req()))
    request = seen[0]
    assert request.method == "POST" and request.url.path == "/api/chat"
    assert json.loads(request.content) == {
        "model": "gemma4:e4b",
        "messages": [{"role": "user", "content": "hello"}],
        "stream": stream,
        "think": False,
        "options": {"num_ctx": 8192},
    }
    assert request.extensions["timeout"] == {"connect": 12.5, "read": 12.5, "write": 12.5, "pool": 12.5}


def test_options_only_when_set() -> None:
    seen: list[httpx.Request] = []
    asyncio.run(_model(_ok(seen)).complete(_req(max_output_tokens=50, temperature=0.0)))
    body = json.loads(seen[0].content)
    assert body["options"] == {"num_ctx": 8192, "num_predict": 50, "temperature": 0.0}
    assert "tools" not in body and "format" not in body


def test_usage_from_provider() -> None:
    result = asyncio.run(_model(_ok()).complete(_req()))
    u = result.usage
    assert u.token_source is TokenSource.PROVIDER and (u.input_tokens, u.output_tokens) == (26, 3)
    assert u.operation is Operation.CHAT and u.estimated_cost_usd == 0 and result.finish_reason == "stop"


@pytest.mark.parametrize(
    "extra",
    [
        {"prompt_eval_count": None},
        {"eval_count": None},
        {"prompt_eval_count": -1},
        {"eval_count": True},
        {"eval_count": 1.5},
        {"prompt_eval_count": "26"},
    ],
    ids=["no-prompt", "no-eval", "negative", "bool", "float", "string"],
)
def test_usage_estimated_when_a_count_is_missing_or_invalid(extra) -> None:
    body = _final(extra, content="Hello world")
    for key, value in extra.items():
        if value is None:
            del body[key]
    usage = asyncio.run(_model(lambda r: httpx.Response(200, json=body)).complete(_req(ARABIC))).usage
    assert usage.token_source is TokenSource.ESTIMATED
    assert usage.input_tokens > 0 and usage.output_tokens > 0


_TIMING_KEYS = {
    "total_duration": 5_000_000,
    "load_duration": 1_500_000,
    "prompt_eval_duration": 2_000_000,
    "eval_duration": 3_250_000,
}


def _complete_usage(extra: dict, drop: tuple[str, ...] = ()):
    body = _final(extra, content="Hello world")
    for key in drop:
        del body[key]
    return asyncio.run(_model(lambda r: httpx.Response(200, json=body)).complete(_req())).usage


def test_complete_maps_durations_ns_to_ms_and_cached_count() -> None:
    u = _complete_usage({**_TIMING_KEYS, "prompt_eval_cached_count": 20})
    assert u.timings is not None
    assert (u.timings.total_ms, u.timings.load_ms, u.timings.prefill_ms, u.timings.decode_ms) == (
        5.0,
        1.5,
        2.0,
        3.25,
    )
    assert u.cache_read_input_tokens == 20 and u.input_tokens == 26
    assert u.estimated_cost_usd == Decimal(0)


def test_missing_eval_duration_only_blanks_decode() -> None:
    extra = {k: v for k, v in _TIMING_KEYS.items() if k != "eval_duration"}
    t = _complete_usage(extra).timings
    assert t is not None and t.decode_ms is None
    assert (t.total_ms, t.load_ms, t.prefill_ms) == (5.0, 1.5, 2.0)


@pytest.mark.parametrize("bad", [-1, True, 1.5, "7"], ids=["negative", "bool", "float", "string"])
def test_invalid_timing_and_cached_values_are_dropped(bad) -> None:
    u = _complete_usage({**_TIMING_KEYS, "total_duration": bad, "prompt_eval_cached_count": bad})
    assert u.timings is not None and u.timings.total_ms is None and u.timings.load_ms == 1.5
    assert u.cache_read_input_tokens == 0


def test_no_timing_fields_gives_none_and_zero_cached() -> None:
    u = _complete_usage({})
    assert u.timings is None and u.cache_read_input_tokens == 0


def test_stream_final_with_and_without_timings() -> None:
    async def go(final: dict):
        content = _nd(_chunk("a"), final)
        return [c async for c in _model(lambda r: httpx.Response(200, content=content)).stream(_req())]

    plain = asyncio.run(go(_final()))[-1].usage
    assert plain is not None and plain.timings is None and plain.cache_read_input_tokens == 0
    rich = asyncio.run(go(_final({**_TIMING_KEYS, "prompt_eval_cached_count": 4})))[-1].usage
    assert rich is not None and rich.timings is not None and rich.timings.decode_ms == 3.25
    assert rich.cache_read_input_tokens == 4


@pytest.mark.parametrize(
    ("extra", "reported", "tokens"),
    [
        ({"prompt_eval_cached_count": 0}, True, 0),
        ({"prompt_eval_cached_count": 20}, True, 20),
        ({}, False, 0),
        ({"prompt_eval_cached_count": -1}, False, 0),
        ({"prompt_eval_cached_count": True}, False, 0),
        ({"prompt_eval_cached_count": 1.5}, False, 0),
        ({"prompt_eval_cached_count": "3"}, False, 0),
    ],
    ids=["zero", "twenty", "absent", "negative", "bool", "float", "string"],
)
def test_cache_read_reported_flag(extra, reported, tokens) -> None:
    u = _complete_usage(extra)
    assert u.cache_read_reported is reported and u.cache_read_input_tokens == tokens


def test_stream_cache_read_reported_flag() -> None:
    async def go(final: dict):
        content = _nd(_chunk("a"), final)
        return [c async for c in _model(lambda r: httpx.Response(200, content=content)).stream(_req())]

    with_count = asyncio.run(go(_final({"prompt_eval_cached_count": 0})))[-1].usage
    without = asyncio.run(go(_final()))[-1].usage
    assert with_count.cache_read_reported is True and without.cache_read_reported is False


def test_ledger_totals_sum_cache_read_tokens() -> None:
    ledger = UsageLedger()
    ledger.append(_complete_usage({"prompt_eval_cached_count": 20}))
    ledger.append(_complete_usage({}))
    totals = ledger.totals()
    assert (totals.input_tokens, totals.output_tokens, totals.cache_read_input_tokens) == (52, 6, 20)
    assert totals.cost_usd == Decimal(0) and totals.unknown_cost_calls == 0


def test_stream_usage_and_operation() -> None:
    async def go():
        return [c async for c in _model(_ok()).stream(_req())]

    chunks = asyncio.run(go())
    assert [c.delta for c in chunks] == ["Hello", " world", ""]
    assert chunks[-1].usage is not None and chunks[-1].usage.operation is Operation.CHAT_STREAM
    assert chunks[-1].usage.token_source is TokenSource.PROVIDER
    assert all(c.usage is None for c in chunks[:-1])


def test_stream_usage_estimated_without_counts() -> None:
    final = _final()
    del final["prompt_eval_count"]
    content = _nd(_chunk("abcdefgh"), final)

    async def go():
        return [c async for c in _model(lambda r: httpx.Response(200, content=content)).stream(_req(ARABIC))]

    usage = asyncio.run(go())[-1].usage
    assert usage.token_source is TokenSource.ESTIMATED and usage.input_tokens > 0 and usage.output_tokens == 2


def test_length_finish_reason() -> None:
    body = _final({"done_reason": "length"}, content="cut")
    result = asyncio.run(_model(lambda r: httpx.Response(200, json=body)).complete(_req()))
    assert result.finish_reason == "length"


@pytest.mark.parametrize("reason", [None, "load", "unload", "weird"])
def test_bad_done_reason(reason) -> None:
    body = _final({"done_reason": reason}, content="x")
    if reason is None:
        del body["done_reason"]
    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(_model(lambda r: httpx.Response(200, json=body)).complete(_req()))
    assert exc.value.reason == "bad_response"

    async def go():
        return [c async for c in _model(lambda r: httpx.Response(200, content=_nd(_chunk("x"), body))).stream(_req())]

    with pytest.raises(ProviderCallError) as exc2:
        asyncio.run(go())
    assert exc2.value.reason == "bad_response"


def _stream_error(content: bytes) -> ProviderCallError:
    async def go():
        return [c async for c in _model(lambda r: httpx.Response(200, content=content)).stream(_req())]

    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(go())
    return exc.value


def test_error_line_mid_stream() -> None:
    err = _stream_error(_nd(_chunk("a"), {"error": "secret text"}))
    assert err.reason == "bad_response" and "secret" not in str(err)


def test_invalid_json_line() -> None:
    assert _stream_error(_nd(_chunk("a")) + b"{not json\n").reason == "bad_response"


def test_stream_ends_without_done() -> None:
    assert _stream_error(_nd(_chunk("a"), _chunk("b"))).reason == "bad_response"


def test_non_object_line() -> None:
    assert _stream_error(b"[1, 2]\n").reason == "bad_response"


def test_complete_error_and_status() -> None:
    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(_model(lambda r: httpx.Response(200, json={"error": "x"})).complete(_req()))
    assert exc.value.reason == "bad_response"
    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(_model(lambda r: httpx.Response(404, json={"error": "nope"})).complete(_req()))
    assert exc.value.reason == "model_not_found"


def test_stream_status_codes() -> None:
    async def go(status: int):
        return [c async for c in _model(lambda r: httpx.Response(status, json={"error": "x"})).stream(_req())]

    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(go(404))
    assert exc.value.reason == "model_not_found" and exc.value.status == 404
    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(go(500))
    assert exc.value.reason == "bad_response" and exc.value.status == 500


def test_stream_transport_error_maps() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async def go():
        return [c async for c in _model(handler).stream(_req())]

    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(go())
    assert exc.value.reason == "connection"


class _ClosableStream(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.closed = False

    async def __aiter__(self):
        yield _nd(_chunk("one"))
        yield _nd(_chunk("two"))
        yield _nd(_final())

    async def aclose(self) -> None:
        self.closed = True


def test_early_break_closes_response() -> None:
    stream = _ClosableStream()

    async def go() -> list[str]:
        model = _model(lambda r: httpx.Response(200, stream=stream))
        got: list[str] = []
        async with aclosing(model.stream(_req())) as gen:
            async for chunk in gen:
                got.append(chunk.delta)
                break
        return got

    assert asyncio.run(go()) == ["one"]
    assert stream.closed


def test_full_stream_closes_response() -> None:
    stream = _ClosableStream()

    async def go() -> None:
        async for _ in _model(lambda r: httpx.Response(200, stream=stream)).stream(_req()):
            pass

    asyncio.run(go())
    assert stream.closed


def test_constructor_refuses_unsupported_capabilities() -> None:
    base = ollama_chat_profile()
    for field in ("vision",):  # structured_output since P8.5-03b, tool_calling since P8.6-04
        caps = base.capabilities.model_copy(update={field: True})
        profile = base.model_copy(update={"capabilities": caps})
        with pytest.raises(ProviderError, match=field):
            OllamaChatModel(profile, api_base="http://localhost:11434")


def test_tools_and_schema_refused_without_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    tool = ToolSpec(name="lookup", description="d", parameters_schema={"type": "object"})
    with pytest.raises(MissingCapabilityError):
        asyncio.run(_model(handler).complete(_req(tools=(tool,))))
    with pytest.raises(MissingCapabilityError):
        asyncio.run(_model(handler).complete(_req(response_schema={"type": "object"})))


def test_stream_with_malformed_api_base_maps_to_bad_response():
    model = OllamaChatModel(
        ollama_chat_profile(), api_base="http://[::1", transport=httpx.MockTransport(lambda r: None)
    )

    async def consume():
        async for _ in model.stream(_req()):
            pass

    with pytest.raises(ProviderCallError) as info:
        asyncio.run(consume())
    assert info.value.reason == "bad_response"
    assert "[::1" not in str(info.value)


# --- tool calling (P8.6-04) ---

_TOOL = ToolSpec(name="lookup", description="Look up a thing", parameters_schema={"type": "object"})


def _tool_model(handler) -> OllamaChatModel:
    return OllamaChatModel(
        ollama_chat_profile(tool_calling=True),
        api_base="http://localhost:11434",
        transport=httpx.MockTransport(handler),
    )


def _tool_reply(calls: list, **extra) -> dict:
    body = _final(extra)
    body["message"] = {"role": "assistant", "content": "", "tool_calls": calls}
    return body


@pytest.mark.parametrize("check", CHAT_CHECKS, ids=[c.__name__ for c in CHAT_CHECKS])
def test_chat_contract_with_tool_calling_profile(check) -> None:
    asyncio.run(check(_tool_model(_ok())))


def test_tool_payload_and_tool_messages() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_final(content="done"))

    call = ToolCall(id="call_9", name="lookup", arguments={"q": "x"})
    request = ChatRequest(
        messages=(
            ChatMessage(role="user", content="hi"),
            ChatMessage(role="assistant", content="", tool_calls=(call,)),
            ChatMessage(role="tool", content="result", tool_call_id="call_9", tool_name="lookup"),
        ),
        tools=(_TOOL,),
    )
    asyncio.run(_tool_model(handler).complete(request))
    body = json.loads(seen[0].content)
    function = {"name": "lookup", "description": "Look up a thing", "parameters": {"type": "object"}}
    assert body["tools"] == [{"type": "function", "function": function}]
    assert body["messages"][1] == {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "lookup", "arguments": {"q": "x"}}}],
    }
    assert body["messages"][2] == {"role": "tool", "content": "result", "tool_name": "lookup"}
    assert "format" not in body


def test_tool_call_reply_with_done_reason_stop() -> None:
    reply = _tool_reply(
        [
            {"id": "srv_1", "function": {"index": 0, "name": "lookup", "arguments": {"q": "a"}}},
            {"function": {"name": "lookup", "arguments": '{"q": "b"}'}},
        ]
    )
    result = asyncio.run(_tool_model(lambda r: httpx.Response(200, json=reply)).complete(_req(tools=(_TOOL,))))
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls == (
        ToolCall(id="srv_1", name="lookup", arguments={"q": "a"}),
        ToolCall(id="call_1", name="lookup", arguments={"q": "b"}),
    )
    assert result.usage.input_tokens == 26


@pytest.mark.parametrize(
    "call",
    [
        {"function": {"name": "other", "arguments": {}}},
        {"function": {"name": "lookup", "arguments": [1]}},
        {"function": {"name": "lookup", "arguments": "not json"}},
        {"function": {"name": "lookup"}},
        {"name": "lookup"},
    ],
)
def test_bad_tool_call_is_bad_response_with_usage(call) -> None:
    reply = _tool_reply([call])
    with pytest.raises(ProviderCallError) as info:
        asyncio.run(_tool_model(lambda r: httpx.Response(200, json=reply)).complete(_req(tools=(_TOOL,))))
    assert info.value.reason == "bad_response"
    assert info.value.usage is not None and info.value.usage.input_tokens == 26


def test_tools_without_calls_keep_done_reason_rules() -> None:
    ok = _tool_model(lambda r: httpx.Response(200, json=_final(content="plain")))
    assert asyncio.run(ok.complete(_req(tools=(_TOOL,)))).finish_reason == "stop"
    bad = _tool_model(lambda r: httpx.Response(200, json=_final({"done_reason": "weird"}, content="x")))
    with pytest.raises(ProviderCallError) as info:
        asyncio.run(bad.complete(_req(tools=(_TOOL,))))
    assert info.value.reason == "bad_response"


def test_tools_with_schema_and_stream_with_tools_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    base = ollama_chat_profile(tool_calling=True)
    caps = base.capabilities.model_copy(update={"structured_output": True})
    model = OllamaChatModel(
        base.model_copy(update={"capabilities": caps}),
        api_base="http://localhost:11434",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(UnsupportedRequestError):
        asyncio.run(model.complete(_req(tools=(_TOOL,), response_schema={"type": "object"})))

    async def go() -> None:
        async for _ in model.stream(_req(tools=(_TOOL,))):
            pass

    with pytest.raises(UnsupportedRequestError):
        asyncio.run(go())


def test_model_capabilities_via_api_show() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"capabilities": ["completion", "tools"]})

    caps = asyncio.run(
        ollama_model_capabilities("http://localhost:11434", "gemma4:e4b", transport=httpx.MockTransport(handler))
    )
    assert caps == frozenset({"completion", "tools"})
    assert seen[0].url.path == "/api/show" and json.loads(seen[0].content) == {"model": "gemma4:e4b"}
    for body in ({}, {"capabilities": "tools"}, {"capabilities": [1]}):
        transport = httpx.MockTransport(lambda r, b=body: httpx.Response(200, json=b))
        with pytest.raises(ProviderCallError):
            asyncio.run(ollama_model_capabilities("http://localhost:11434", "m", transport=transport))


def test_stream_final_chunk_carries_finish_reason() -> None:
    for reason in ("stop", "length"):
        content = _nd(_chunk("a"), _final({"done_reason": reason}))
        chunks = asyncio.run(_collect(_model(lambda r, c=content: httpx.Response(200, content=c))))
        assert chunks[-1].finish_reason == reason
        assert all(c.finish_reason is None for c in chunks[:-1])


@pytest.mark.parametrize("bad", [None, "weird"])
def test_stream_missing_or_unknown_done_reason_is_protocol_error(bad) -> None:
    final = _final()
    if bad is None:
        del final["done_reason"]
    else:
        final["done_reason"] = bad
    content = _nd(_chunk("a"), final)
    with pytest.raises(ProviderCallError) as ei:
        asyncio.run(_collect(_model(lambda r: httpx.Response(200, content=content))))
    assert ei.value.reason == "bad_response"


async def _collect(model):
    return [c async for c in model.stream(_req())]
