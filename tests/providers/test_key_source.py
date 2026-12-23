"""Provider key source resolution and compatibility tests."""

import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr
from rag_foundry_providers.capabilities import Capabilities, ModelKind, ModelProfile
from rag_foundry_providers.config import Endpoint, ProvidersConfig
from rag_foundry_providers.errors import MissingCredentialError
from rag_foundry_providers.factories import AdapterRegistry, default_adapter_registry
from rag_foundry_providers.keys import MappingKeySource
from rag_foundry_providers.pipeline import build_registry


def _profile(kind: ModelKind = ModelKind.CHAT, *, local: bool = False) -> ModelProfile:
    return ModelProfile(
        id="chat",
        provider="anthropic" if not local else "ollama",
        model="m",
        kind=kind,
        capabilities=Capabilities(local=local),
    )


def _anthropic_call(model, request_seen: list) -> None:
    from rag_foundry_providers.messages import ChatMessage, ChatRequest

    try:
        asyncio.run(model.complete(ChatRequest(messages=(ChatMessage(role="user", content="q"),))))
    except Exception:  # The empty fake reply may be rejected; only the sent headers matter here.
        pass
    assert request_seen, "no request was sent"


def _openai_call(model, request_seen: list) -> None:
    try:
        asyncio.run(model.embed(["a"]))
    except Exception:  # The empty fake reply may be rejected; only the sent headers matter here.
        pass
    assert request_seen, "no request was sent"


@pytest.mark.parametrize("env_value", [None, "different-env-value"])
@pytest.mark.parametrize("adapter", ["anthropic", "openai_compatible"])
def test_source_key_is_sent_and_wins_over_environment(
    monkeypatch: pytest.MonkeyPatch, adapter: str, env_value: str | None
) -> None:
    if env_value is None:
        monkeypatch.delenv("TEST_PROVIDER_KEY", raising=False)
    else:
        monkeypatch.setenv("TEST_PROVIDER_KEY", env_value)
    secret = "fake-source-key"
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    if adapter == "anthropic":
        endpoint = Endpoint.model_construct(id="ep", adapter="anthropic", local=False, api_key_env="TEST_PROVIDER_KEY")
        profile = _profile()
    else:
        endpoint = Endpoint.model_construct(
            id="ep",
            adapter="openai_compatible",
            local=False,
            base_url="https://example.invalid/v1",
            api_key_env="TEST_PROVIDER_KEY",
        )
        profile = ModelProfile(
            id="emb",
            provider="openai_compatible",
            model="m",
            kind=ModelKind.EMBEDDING,
            capabilities=Capabilities(local=False, embedding_dim=2),
        )
    model = default_adapter_registry().build(
        profile, endpoint, transport=transport, keys=MappingKeySource({"ep": SecretStr(secret)})
    )
    (_anthropic_call if adapter == "anthropic" else _openai_call)(model, seen)

    # Anthropic adapter authenticates with Bearer (see _anthropic_http); x-api-key is not sent.
    assert seen[0].headers["authorization"] == f"Bearer {secret}"
    assert "different-env-value" not in json.dumps(dict(seen[0].headers))
    assert secret not in repr(model)


class _SpyKeys:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def key_for(self, endpoint_id: str) -> SecretStr | None:
        self.calls.append(endpoint_id)
        return SecretStr("fake-spy-key")


@pytest.mark.parametrize("adapter", ["ollama", "fake"])
def test_key_source_not_consulted_for_factories_that_take_no_key(adapter: str) -> None:
    spy = _SpyKeys()
    endpoint = Endpoint.model_construct(
        id="ep", adapter=adapter, local=True, base_url="http://127.0.0.1:11434", api_key_env=None
    )
    profile = ModelProfile(
        id="chat",
        provider=adapter,
        model="m",
        kind=ModelKind.CHAT,
        capabilities=Capabilities(local=True),
    )
    model = default_adapter_registry().build(profile, endpoint, keys=spy)
    assert model is not None
    assert spy.calls == []


def test_ollama_endpoint_builds_with_source_holding_a_key() -> None:
    endpoint = Endpoint.model_construct(
        id="ep", adapter="ollama", local=True, base_url="http://127.0.0.1:11434", api_key_env=None
    )
    model = default_adapter_registry().build(
        _profile(local=True), endpoint, keys=MappingKeySource({"ep": SecretStr("fake-unused-key")})
    )
    assert model is not None
    assert "fake-unused-key" not in repr(model)


def test_empty_mapping_source_is_still_consulted() -> None:
    # `keys is not None`, not truthiness: an empty (falsy-looking) source must behave like any source.
    class EmptyFalsy(_SpyKeys):
        def __bool__(self) -> bool:
            return False

        def key_for(self, endpoint_id: str) -> SecretStr | None:
            self.calls.append(endpoint_id)
            return SecretStr("fake-falsy-key")

    spy = EmptyFalsy()
    endpoint = Endpoint.model_construct(id="ep", adapter="anthropic", local=False, api_key_env=None)
    model = default_adapter_registry().build(_profile(), endpoint, keys=spy)
    assert spy.calls == ["ep"]
    assert model._key.get_secret_value() == "fake-falsy-key"


def test_no_source_uses_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_PROVIDER_KEY", "fake-env-key")
    endpoint = Endpoint.model_construct(id="ep", adapter="anthropic", local=False, api_key_env="TEST_PROVIDER_KEY")
    model = default_adapter_registry().build(_profile(), endpoint)
    assert model._key.get_secret_value() == "fake-env-key"


def test_empty_source_falls_back_to_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_PROVIDER_KEY", "fake-env-fallback")
    endpoint = Endpoint.model_construct(id="ep", adapter="anthropic", local=False, api_key_env="TEST_PROVIDER_KEY")
    model = default_adapter_registry().build(_profile(), endpoint, keys=MappingKeySource({}))
    assert model._key.get_secret_value() == "fake-env-fallback"


def test_invalid_source_key_error_does_not_include_key() -> None:
    secret = "bad key value"
    endpoint = Endpoint.model_construct(id="ep", adapter="anthropic", local=False, api_key_env=None)
    with pytest.raises(MissingCredentialError) as error:
        default_adapter_registry().build(_profile(), endpoint, keys=MappingKeySource({"ep": SecretStr(secret)}))
    assert secret not in str(error.value)
    assert secret not in repr(error.value)
    assert secret not in str(error.value.args)


def test_mapping_source_repr_hides_values() -> None:
    secret = "fake-private-key"
    assert secret not in repr(MappingKeySource({"ep": SecretStr(secret)}))


def test_build_registry_accepts_source_key_for_paid_profile() -> None:
    config = ProvidersConfig.model_validate(
        {
            "schema_version": 1,
            "endpoints": [
                {
                    "id": "anthropic",
                    "adapter": "anthropic",
                    "api_key_env": "TEST_PROVIDER_KEY",
                    "local": False,
                }
            ],
            "profiles": [
                {
                    "id": "chat",
                    "provider": "anthropic",
                    "model": "m",
                    "kind": "chat",
                    "capabilities": {},
                }
            ],
            "stages": {"generator": "chat"},
        }
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    result = build_registry(
        config,
        stages=["generator"],
        transports={"anthropic": transport},
        budget=object(),  # Construction only; the fake transport is never called.
        keys=MappingKeySource({"anthropic": SecretStr("fake-source-key")}),
    )
    assert result.chat("chat") is not None


@pytest.mark.parametrize("source", [None, MappingKeySource({})])
def test_old_custom_factory_signature_builds_without_key(source) -> None:
    class LegacyFactory:
        name = "legacy"
        kinds = frozenset({ModelKind.CHAT})
        requires_base_url = False
        requires_api_key = False

        def build(self, profile, endpoint, *, transport, clock):
            return (profile.id, endpoint.id, transport, clock)

    registry = AdapterRegistry()
    registry.register(LegacyFactory())
    endpoint = Endpoint.model_construct(id="ep", adapter="legacy", local=True, api_key_env=None)
    result = registry.build(_profile(local=True), endpoint, keys=source)
    assert result[:2] == ("chat", "ep")
