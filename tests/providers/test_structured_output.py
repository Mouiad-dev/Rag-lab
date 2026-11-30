import asyncio
import json

import httpx
import pytest
from rag_foundry_providers.adapters.anthropic import (
    AnthropicChatModel,
    UnsupportedRequestError,
    anthropic_haiku_profile,
)
from rag_foundry_providers.adapters.ollama import OllamaChatModel, ollama_chat_profile
from rag_foundry_providers.contract_checks import check_chat_structured
from rag_foundry_providers.errors import ProviderCallError
from rag_foundry_providers.fake import ScriptedStructuredChat, fake_chat_profile
from rag_foundry_providers.messages import ChatMessage, ChatRequest
from rag_foundry_providers.structured import check_schema_subset, validate_instance

SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string", "enum": ["yes", "no"]},
        "score": {"type": "number"},
        "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1},
    },
    "required": ["answer", "score", "tags"],
    "additionalProperties": False,
}
VALUE = {"answer": "yes", "score": 0.5, "tags": ["ok"]}
ANTHROPIC_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string", "enum": ["yes", "no"]}},
    "required": ["answer"],
    "additionalProperties": False,
}
ANTHROPIC_VALUE = {"answer": "yes"}


def _structured(profile):
    caps = profile.capabilities.model_copy(update={"structured_output": True})
    return profile.model_copy(update={"capabilities": caps})


def _request():
    return ChatRequest(
        messages=(ChatMessage(role="user", content="Return the requested object."),), response_schema=SCHEMA
    )


def test_subset_checker_and_instance_validation():
    check_schema_subset(SCHEMA)
    assert validate_instance(SCHEMA, VALUE)
    assert not validate_instance(SCHEMA, {**VALUE, "extra": True})
    for invalid in (
        {"type": "object", "$ref": "#"},
        {"type": "string", "oneOf": []},
        {"type": "number", "minimum": 0},
        {"type": "number", "maximum": 1},
        {"type": "string", "maxLength": 5},
        {"type": "array", "items": {"type": "string"}, "maxItems": 3},
        {"type": "array", "items": {"type": "string"}, "minItems": 2},
        {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},
        {"type": "object", "properties": {"a": {"type": "string"}}, "required": [], "additionalProperties": False},
        {"type": "object", "additionalProperties": True},
    ):
        with pytest.raises(ValueError):
            check_schema_subset(invalid)


TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string"},
        "mechanism_summary": {"type": "string"},
        "nearest_ids": {"type": "array", "items": {"type": "string"}},
        "novelty": {"type": "string"},
        "maturity": {"type": "string", "enum": ["paper_only", "code", "production_use"]},
        "suggested_phase": {"type": "integer"},
        "confidence": {"type": "number"},
        "claims": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "source_url": {"type": "string"}},
                "required": ["text", "source_url"],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "category",
        "mechanism_summary",
        "nearest_ids",
        "novelty",
        "maturity",
        "suggested_phase",
        "confidence",
        "claims",
    ],
    "additionalProperties": False,
}
TRIAGE_VALUE = {
    "category": "retrieval",
    "mechanism_summary": "Summary",
    "nearest_ids": ["R01"],
    "novelty": "new",
    "maturity": "code",
    "suggested_phase": 4,
    "confidence": 0.7,
    "claims": [{"text": "A claim", "source_url": "https://example.org/p"}],
}


def test_triage_shaped_schema_is_accepted_and_validated():
    check_schema_subset(TRIAGE_SCHEMA)
    assert validate_instance(TRIAGE_SCHEMA, TRIAGE_VALUE)
    bad_instances = (
        {**TRIAGE_VALUE, "claims": []},
        {**TRIAGE_VALUE, "maturity": "alpha"},
        {**TRIAGE_VALUE, "suggested_phase": 1.5},
        {**TRIAGE_VALUE, "claims": [{"text": "x"}]},
        {k: v for k, v in TRIAGE_VALUE.items() if k != "novelty"},
        {**TRIAGE_VALUE, "extra": 1},
    )
    for bad in bad_instances:
        assert not validate_instance(TRIAGE_SCHEMA, bad)


def test_anthropic_sends_triage_schema_in_output_config(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    captured = []

    def handler(request):
        captured.append(json.loads(request.content))
        body = {
            "content": [{"type": "text", "text": json.dumps(TRIAGE_VALUE)}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 3, "output_tokens": 5},
        }
        return httpx.Response(200, json=body)

    model = AnthropicChatModel(_structured(anthropic_haiku_profile()), transport=httpx.MockTransport(handler))
    request = ChatRequest(messages=(ChatMessage(role="user", content="Triage."),), response_schema=TRIAGE_SCHEMA)
    result = asyncio.run(model.complete(request))
    assert captured[0]["output_config"] == {"format": {"type": "json_schema", "schema": TRIAGE_SCHEMA}}
    assert result.structured == TRIAGE_VALUE


def _stream_requests_are_refused(model, calls):
    async def run():
        async for _ in model.stream(_request()):
            pass

    with pytest.raises(UnsupportedRequestError):
        asyncio.run(run())
    assert calls == []


def test_ollama_stream_with_schema_makes_no_request():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    model = OllamaChatModel(
        _structured(ollama_chat_profile()), api_base="http://ollama.test", transport=httpx.MockTransport(handler)
    )
    _stream_requests_are_refused(model, calls)


def test_anthropic_stream_with_schema_makes_no_request(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    model = AnthropicChatModel(_structured(anthropic_haiku_profile()), transport=httpx.MockTransport(handler))
    _stream_requests_are_refused(model, calls)


def test_fake_stream_with_schema_is_refused_and_returns_copy():
    model = ScriptedStructuredChat(_structured(fake_chat_profile(id="fake-structured")), [VALUE])
    _stream_requests_are_refused(model, [])
    result = asyncio.run(model.complete(_request()))
    result.structured["tags"].append("mutated")
    assert VALUE["tags"] == ["ok"]


def test_anthropic_refusal_without_usage_is_bad_response(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    def handler(request):
        return httpx.Response(200, json={"content": [], "stop_reason": "refusal"})

    model = AnthropicChatModel(_structured(anthropic_haiku_profile()), transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(model.complete(_request()))
    assert exc.value.reason == "bad_response"


def test_anthropic_invalid_json_without_usage_is_bad_response(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    def handler(request):
        return httpx.Response(200, json={"content": [{"type": "text", "text": "{"}], "stop_reason": "end_turn"})

    model = AnthropicChatModel(_structured(anthropic_haiku_profile()), transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderCallError) as exc:
        asyncio.run(model.complete(_request()))
    assert exc.value.reason == "bad_response"
    assert exc.value.usage is None


@pytest.mark.parametrize("adapter", ["ollama", "anthropic"])
def test_out_of_subset_schema_is_unsupported_request_before_any_call(adapter, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    if adapter == "ollama":
        model = OllamaChatModel(_structured(ollama_chat_profile()), api_base="http://ollama.test", transport=transport)
    else:
        model = AnthropicChatModel(_structured(anthropic_haiku_profile()), transport=transport)
    bad = ChatRequest(
        messages=(ChatMessage(role="user", content="x"),),
        response_schema={
            "type": "object",
            "properties": {"a": {"type": "string", "maxLength": 5}},
            "required": ["a"],
            "additionalProperties": False,
        },
    )
    with pytest.raises(UnsupportedRequestError):
        asyncio.run(model.complete(bad))
    assert calls == []


async def _test_ollama_schema_and_invalid_outputs_have_usage():
    captured = []
    reply = {
        "message": {"content": json.dumps(VALUE)},
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 2,
        "eval_count": 4,
    }

    def handler(request):
        captured.append(json.loads(request.content))
        return httpx.Response(200, json=reply)

    transport = httpx.MockTransport(handler)
    model = OllamaChatModel(_structured(ollama_chat_profile()), api_base="http://ollama.test", transport=transport)
    result = await model.complete(_request())
    assert captured[0]["format"] == SCHEMA
    assert result.structured == VALUE
    for text in ("{", "[]", json.dumps({**VALUE, "score": "high"})):
        reply["message"]["content"] = text
        with pytest.raises(ProviderCallError) as exc:
            await model.complete(_request())
        assert exc.value.reason == "invalid_structured_output"
        assert exc.value.usage is not None


async def _test_anthropic_native_schema_and_invalid_outputs_have_usage(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    captured = []
    reply = {
        "content": [{"type": "text", "text": json.dumps(ANTHROPIC_VALUE)}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 3, "output_tokens": 5},
    }

    def handler(request):
        captured.append(json.loads(request.content))
        return httpx.Response(200, json=reply)

    model = AnthropicChatModel(_structured(anthropic_haiku_profile()), transport=httpx.MockTransport(handler))
    request = ChatRequest(
        messages=(ChatMessage(role="user", content="Return the requested object."),), response_schema=ANTHROPIC_SCHEMA
    )
    result = await model.complete(request)
    assert captured[0]["output_config"] == {"format": {"type": "json_schema", "schema": ANTHROPIC_SCHEMA}}
    assert result.structured == ANTHROPIC_VALUE
    for text, stop in (
        ("{", "end_turn"),
        ("[]", "end_turn"),
        (json.dumps({"answer": 3}), "end_turn"),
        ("{}", "max_tokens"),
    ):
        reply["content"][0]["text"] = text
        reply["stop_reason"] = stop
        with pytest.raises(ProviderCallError) as exc:
            await model.complete(request)
        assert exc.value.reason == "invalid_structured_output"
        assert exc.value.usage is not None


async def _test_fake_scripted_order_and_contract_schema_failure():
    profile = _structured(fake_chat_profile(id="fake-structured"))
    model = ScriptedStructuredChat(profile, [VALUE, "not json"])
    assert (await model.complete(_request())).structured == VALUE
    with pytest.raises(ProviderCallError) as exc:
        await model.complete(_request())
    assert exc.value.reason == "invalid_structured_output" and exc.value.usage is not None


async def _test_shared_structured_contract_for_fake_and_mocked_adapters(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    fake = ScriptedStructuredChat(_structured(fake_chat_profile()), [{"answer": "ok"}, {"answer": 3}])
    await check_chat_structured(fake)

    def make_transport(provider):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            value = {"answer": "ok"} if calls == 1 else {"answer": 3}
            if provider == "ollama":
                body = {"message": {"content": json.dumps(value)}, "done": True, "done_reason": "stop"}
            else:
                body = {
                    "content": [{"type": "text", "text": json.dumps(value)}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                }
            return httpx.Response(200, json=body)

        return httpx.MockTransport(handler)

    ollama = OllamaChatModel(
        _structured(ollama_chat_profile()), api_base="http://ollama.test", transport=make_transport("ollama")
    )
    anthropic = AnthropicChatModel(_structured(anthropic_haiku_profile()), transport=make_transport("anthropic"))
    # Contract uses its own required answer schema, with usage and failure behavior exercised.
    await check_chat_structured(ollama)
    await check_chat_structured(anthropic)


def test_ollama_schema_and_invalid_outputs_have_usage():
    asyncio.run(_test_ollama_schema_and_invalid_outputs_have_usage())


def test_anthropic_native_schema_and_invalid_outputs_have_usage(monkeypatch):
    asyncio.run(_test_anthropic_native_schema_and_invalid_outputs_have_usage(monkeypatch))


def test_fake_scripted_order_and_contract_schema_failure():
    asyncio.run(_test_fake_scripted_order_and_contract_schema_failure())


def test_shared_structured_contract_for_fake_and_mocked_adapters(monkeypatch):
    asyncio.run(_test_shared_structured_contract_for_fake_and_mocked_adapters(monkeypatch))


def test_config_gates_structured_output_by_adapter():
    from rag_foundry_providers.config import ProvidersConfig, ProvidersConfigError

    base = {
        "schema_version": 1,
        "endpoints": [{"id": "provider", "adapter": "ollama", "base_url": "http://127.0.0.1:11434", "local": True}],
        "profiles": [
            {
                "id": "chat",
                "provider": "provider",
                "model": "m",
                "kind": "chat",
                "capabilities": {"local": True, "structured_output": True},
            }
        ],
        "stages": {},
    }
    ProvidersConfig.model_validate(base)
    base["endpoints"][0]["adapter"] = "openai_compatible"
    with pytest.raises(ProvidersConfigError):
        ProvidersConfig.model_validate(base)
