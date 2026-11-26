"""Web search port (ADR-0024). Vendor adapters live elsewhere; this file has no network code.

Results are untrusted public web metadata. The privacy gate that decides whether a call may happen
at all is `rag_foundry_answering.web_policy`.
"""

from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class WebResult(_Frozen):
    url: str = Field(max_length=2048)
    title: str = Field(max_length=300)
    snippet: str = Field(max_length=2000)
    published_at: datetime | None = None
    rank: int = Field(ge=1)

    @field_validator("url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        if not value.lower().startswith(("http://", "https://")):
            raise ValueError("url must be http or https")
        return value


class WebSearchResponse(_Frozen):
    provider_id: str
    results: tuple[WebResult, ...] = ()


@runtime_checkable
class WebSearch(Protocol):
    """One search attempt per call. No retry here (ADR-0001, ADR-0024)."""

    provider_id: str

    async def search(self, query: str, *, max_results: int) -> WebSearchResponse: ...


class FakeWebSearch:
    """Scripted results for exact queries. No socket, no clock."""

    def __init__(
        self,
        results_by_query: dict[str, tuple[WebResult, ...]] | None = None,
        provider_id: str = "fake-web",
    ) -> None:
        self.provider_id = provider_id
        self._results = dict(results_by_query or {})
        self.received: list[tuple[str, int]] = []

    async def search(self, query: str, *, max_results: int) -> WebSearchResponse:
        self.received.append((query, max_results))
        return WebSearchResponse(provider_id=self.provider_id, results=tuple(self._results.get(query, ())))
