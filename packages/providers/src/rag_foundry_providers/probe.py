"""Free provider connection checks using model-list endpoints only.

Official endpoint references (retrieved 2026-12-21):
- Ollama: https://docs.ollama.com/api/tags (GET /api/tags)
- Anthropic: https://platform.claude.com/docs/en/api/models/list (GET /v1/models)
- OpenAI: https://developers.openai.com/api/reference/resources/models/methods/list (GET /v1/models)

Responses are discarded after at most 64 KiB. No model inference endpoint is called.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import SecretStr

from rag_foundry_providers.adapters._anthropic_http import ANTHROPIC_VERSION
from rag_foundry_providers.adapters._anthropic_http import build_headers as _anthropic_headers
from rag_foundry_providers.adapters._openai_http import build_headers as _openai_headers
from rag_foundry_providers.config import Endpoint
from rag_foundry_providers.errors import MissingCredentialError

ProbeStatus = Literal["ok", "auth_failed", "unreachable", "failed", "not_tested"]
_READ_LIMIT = 64 * 1024


@dataclass(frozen=True)
class ProbeResult:
    status: ProbeStatus
    http_status: int | None


def _request_details(endpoint: Endpoint, api_key: SecretStr | None) -> tuple[str, str, dict[str, str]] | None:
    adapter = endpoint.adapter
    if adapter == "ollama":
        if endpoint.base_url is None:
            return None
        return endpoint.base_url, "/api/tags", {}
    if adapter == "openai_compatible":
        if endpoint.base_url is None:
            return None
        return endpoint.base_url, "/models", _openai_headers(api_key)
    if adapter == "anthropic":
        base_url = endpoint.base_url or "https://api.anthropic.com"
        headers = {"anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
        if api_key is not None:
            # Keep the adapter's key validation and bearer-header behavior.
            headers = _anthropic_headers(api_key)
        return base_url, "/v1/models", headers
    if adapter == "fake":
        return "", "", {}
    return None


async def probe_endpoint(
    endpoint: Endpoint,
    api_key: SecretStr | None,
    *,
    transport: object | None = None,
    timeout_s: float = 10.0,
) -> ProbeResult:
    """Check reachability and authentication without reading provider response data."""
    try:
        details = _request_details(endpoint, api_key)
    except MissingCredentialError:
        # Invalid key text: report a code only, never the key or the error text.
        return ProbeResult("auth_failed", None)
    if endpoint.adapter == "fake":
        return ProbeResult("ok", None)
    if details is None:
        return ProbeResult("not_tested", None)

    base_url, path, headers = details
    try:
        import httpx
    except ImportError:
        return ProbeResult("not_tested", None)

    try:
        async with httpx.AsyncClient(
            base_url=base_url,
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(timeout_s),
        ) as client:
            async with client.stream("GET", path, headers=headers) as response:
                status = response.status_code
                remaining = _READ_LIMIT
                async for chunk in response.aiter_raw():
                    remaining -= min(remaining, len(chunk))
                    if remaining == 0:
                        break
    except (httpx.ConnectError, httpx.TimeoutException):
        return ProbeResult("unreachable", None)
    except httpx.HTTPError:
        return ProbeResult("failed", None)
    except (ValueError, TypeError):
        return ProbeResult("failed", None)

    if 200 <= status < 300:
        return ProbeResult("ok", status)
    if status in (401, 403):
        return ProbeResult("auth_failed", status)
    return ProbeResult("failed", status)
