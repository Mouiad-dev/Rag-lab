import asyncio
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from rag_foundry_providers.web_search import FakeWebSearch, WebResult, WebSearch, WebSearchResponse


def _result(rank: int = 1, url: str = "https://example.org/a") -> WebResult:
    return WebResult(url=url, title="t", snippet="s", rank=rank)


def test_web_result_validation() -> None:
    with pytest.raises(ValidationError):
        WebResult(url="javascript:alert(1)", title="t", snippet="s", rank=1)
    with pytest.raises(ValidationError):
        WebResult(url="https://x.org/" + "a" * 2048, title="t", snippet="s", rank=1)
    with pytest.raises(ValidationError):
        WebResult(url="https://x.org", title="t" * 301, snippet="s", rank=1)
    with pytest.raises(ValidationError):
        WebResult(url="https://x.org", title="t", snippet="s" * 2001, rank=1)
    with pytest.raises(ValidationError):
        WebResult(url="https://x.org", title="t", snippet="s", rank=0)
    with pytest.raises(ValidationError):
        WebResult(url="https://x.org", title="t", snippet="s", rank=1, extra=1)  # type: ignore[call-arg]
    ok = WebResult(url="http://x.org", title="t", snippet="s", rank=1, published_at=datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ValidationError):
        ok.rank = 2  # type: ignore[misc]


def test_fake_returns_scripted_results_and_records_calls() -> None:
    fake = FakeWebSearch({"hello world": (_result(),)})
    assert isinstance(fake, WebSearch)
    hit = asyncio.run(fake.search("hello world", max_results=3))
    miss = asyncio.run(fake.search("other", max_results=2))
    assert isinstance(hit, WebSearchResponse)
    assert hit.provider_id == "fake-web"
    assert len(hit.results) == 1
    assert miss.results == ()
    assert fake.received == [("hello world", 3), ("other", 2)]
