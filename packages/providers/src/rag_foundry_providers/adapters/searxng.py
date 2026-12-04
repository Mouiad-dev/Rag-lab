"""SearXNG JSON web search adapter. Install with ``rag-foundry-providers[web_searxng]``."""

import os
from datetime import datetime
from typing import Any

from rag_foundry_providers._urls import validate_base_url
from rag_foundry_providers.adapters._ollama_http import load_httpx, map_http_error, status_error
from rag_foundry_providers.errors import MissingCredentialError, ProviderCallError
from rag_foundry_providers.web_search import WebResult, WebSearchResponse


class SearxngWebSearch:
    """One SearXNG `/search` request per call, with no retry."""

    provider_id = "searxng"

    def __init__(self, base_url: str | None = None, timeout_s: float = 10.0, transport: Any = None) -> None:
        if base_url is None:
            base_url = os.environ.get("RAG_SEARXNG_URL", "")
        if not base_url:
            raise MissingCredentialError("RAG_SEARXNG_URL")
        self._base_url = validate_base_url(base_url, "RAG_SEARXNG_URL")
        self._timeout_s = timeout_s
        self._transport = transport

    @staticmethod
    def _published_at(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return value
        if not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value)
        except (ValueError, OverflowError):
            return None

    @staticmethod
    def _text(value: Any, limit: int) -> str:
        return value[:limit] if isinstance(value, str) else ""

    async def search(self, query: str, *, max_results: int) -> WebSearchResponse:
        if max_results <= 0:
            return WebSearchResponse(provider_id=self.provider_id)
        httpx = load_httpx()
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                transport=self._transport,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = await client.get(
                    "/search",
                    params={"q": query, "format": "json"},
                    timeout=httpx.Timeout(self._timeout_s),
                )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            error = map_http_error(httpx, exc, self.provider_id)
        else:
            error = None
        if error is not None:
            raise error

        error = (
            ProviderCallError(self.provider_id, "bad_response", status=response.status_code)
            if response.status_code == 404
            else status_error(self.provider_id, response.status_code)
        )
        if error is not None:
            raise error
        try:
            body = response.json()
        except (ValueError, httpx.DecodingError, RecursionError):
            error = ProviderCallError(self.provider_id, "bad_response", status=response.status_code)
        else:
            error = None
        if error is not None:
            raise error
        if not isinstance(body, dict):
            raise ProviderCallError(self.provider_id, "bad_response", status=response.status_code)

        raw_results = body.get("results", [])
        if not isinstance(raw_results, list):
            raw_results = []
        results: list[WebResult] = []
        for item in raw_results:
            if not isinstance(item, dict) or not isinstance(item.get("url"), str) or not item["url"]:
                continue
            # The adapter preserves the untrusted URL for the downstream web policy gate,
            # which rejects non-http values before any fetch. All other fields are normalized here.
            results.append(
                WebResult.model_construct(
                    url=item["url"][:2048],
                    title=self._text(item.get("title"), 300),
                    snippet=self._text(item.get("content"), 2000),
                    published_at=self._published_at(item.get("publishedDate")),
                    rank=len(results) + 1,
                )
            )
            if len(results) >= max_results:
                break
        return WebSearchResponse(provider_id=self.provider_id, results=tuple(results))
