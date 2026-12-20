from __future__ import annotations

import asyncio
import logging

import httpx
import pytest
from pydantic import SecretStr
from rag_foundry_providers.config import Endpoint
from rag_foundry_providers.probe import ProbeResult, probe_endpoint

KEY = "probe_secret_key_1234567890"


def _probe(*args: object, **kwargs: object) -> ProbeResult:
    return asyncio.run(probe_endpoint(*args, **kwargs))  # type: ignore[arg-type]


class _SingleChunk(httpx.AsyncByteStream):
    def __init__(self, body: bytes = b"") -> None:
        self.body = body

    async def __aiter__(self):
        if self.body:
            yield self.body

    async def aclose(self) -> None:
        return None


def _response(status: int, body: bytes = b"", **kwargs: object) -> httpx.Response:
    return httpx.Response(status, stream=_SingleChunk(body), **kwargs)  # type: ignore[arg-type]


def _endpoint(adapter: str, base_url: str | None = "https://provider.example") -> Endpoint:
    kwargs: dict[str, object] = {
        "id": f"probe-{adapter}",
        "adapter": adapter,
        "base_url": base_url,
        "local": True,
    }
    if adapter in ("openai_compatible", "anthropic"):
        kwargs["api_key_env"] = "PROBE_API_KEY"
    return Endpoint.model_validate(kwargs)


@pytest.mark.parametrize(
    ("adapter", "base_url", "expected_url"),
    [
        ("ollama", "http://localhost:11434", "http://localhost:11434/api/tags"),
        ("openai_compatible", "https://provider.example/v1", "https://provider.example/v1/models"),
        ("anthropic", None, "https://api.anthropic.com/v1/models"),
    ],
)
def test_expected_get_route_and_headers(adapter: str, base_url: str | None, expected_url: str) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _response(200, b"ignored")

    result = _probe(_endpoint(adapter, base_url), SecretStr(KEY), transport=httpx.MockTransport(handle))

    assert result == ProbeResult("ok", 200)
    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert str(seen[0].url) == expected_url
    if adapter == "ollama":
        assert "authorization" not in seen[0].headers
    else:
        assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    if adapter == "anthropic":
        assert seen[0].headers["anthropic-version"] == "2026-10-21"


def test_no_key_omits_auth_and_no_post_is_sent() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _response(200)

    result = _probe(
        _endpoint("openai_compatible", "https://provider.example/v1"),
        None,
        transport=httpx.MockTransport(handle),
    )

    assert result == ProbeResult("ok", 200)
    assert len(seen) == 1
    assert all(request.method != "POST" for request in seen)
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize(
    ("status", "expected"),
    [(200, "ok"), (401, "auth_failed"), (403, "auth_failed"), (500, "failed"), (302, "failed")],
)
def test_status_mapping_and_redirect_not_followed(status: int, expected: str) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _response(status, headers={"location": "https://other.example/models"})

    result = _probe(
        _endpoint("openai_compatible", "https://provider.example/v1"), None, transport=httpx.MockTransport(handle)
    )

    assert result == ProbeResult(expected, status)  # type: ignore[arg-type]
    assert len(seen) == 1
    assert seen[0].url.host == "provider.example"


def test_connect_error_is_unreachable() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("transport detail", request=request)

    result = _probe(_endpoint("ollama", "http://localhost:11434"), None, transport=httpx.MockTransport(handle))
    assert result == ProbeResult("unreachable", None)


def test_fake_and_unknown_adapter_do_no_io() -> None:
    def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError("unexpected request")

    transport = httpx.MockTransport(fail_if_called)
    assert _probe(_endpoint("fake", None), None, transport=transport) == ProbeResult("ok", None)
    unknown = _endpoint("fake", None).model_copy(update={"adapter": "unknown"})
    assert _probe(unknown, None, transport=transport) == ProbeResult("not_tested", None)


def test_response_read_is_capped_at_64_kib() -> None:
    consumed = 0

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal consumed
            for _ in range(40):
                consumed += 4096
                yield b"x" * 4096

        async def aclose(self) -> None:
            return None

    result = _probe(
        _endpoint("ollama", "http://localhost:11434"),
        None,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=Body())),
    )
    assert result == ProbeResult("ok", 200)
    assert consumed == 64 * 1024


def test_key_is_absent_from_result_logs_and_validation_error(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    result = _probe(
        _endpoint("openai_compatible", "https://provider.example/v1"),
        SecretStr(KEY),
        transport=httpx.MockTransport(lambda request: _response(200, KEY.encode())),
    )
    assert KEY not in repr(result)
    assert KEY not in caplog.text


def test_invalid_key_returns_auth_failed_without_request_or_key_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError("unexpected request")

    for adapter in ("openai_compatible", "anthropic"):
        result = _probe(
            _endpoint(adapter, "https://provider.example/v1"),
            SecretStr("has spaces " + KEY),
            transport=httpx.MockTransport(fail_if_called),
        )
        assert result == ProbeResult("auth_failed", None)
        assert KEY not in repr(result)
    assert KEY not in caplog.text


def test_anthropic_without_key_sends_version_but_no_authorization() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _response(200)

    result = _probe(_endpoint("anthropic", None), None, transport=httpx.MockTransport(handle))

    assert result == ProbeResult("ok", 200)
    assert len(seen) == 1
    assert "authorization" not in seen[0].headers
    assert seen[0].headers["anthropic-version"] == "2026-10-21"
