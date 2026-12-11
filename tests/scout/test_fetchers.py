import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from rag_foundry_scout.config import ArxivSources, FeedSources, GithubSources
from rag_foundry_scout.fetchers._common import clean_text
from rag_foundry_scout.fetchers.arxiv import ArxivFetcher
from rag_foundry_scout.fetchers.feed import FeedFetcher
from rag_foundry_scout.fetchers.github import GithubFetcher
from rag_foundry_scout.fetchers.http import GuardedClient

NOW = datetime(2026, 11, 30, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures"


def run(coro):
    return asyncio.run(coro)


def make_client(handler, hosts, *, clock=lambda: NOW):
    return GuardedClient(hosts, 0, transport=httpx.MockTransport(handler), clock=clock)


def test_arxiv_fixture_parses_candidate_and_fixed_retrieval_time():
    body = (FIXTURES / "arxiv.xml").read_bytes()
    fetcher = ArxivFetcher(
        make_client(lambda request: httpx.Response(200, content=body), {"export.arxiv.org"}),
        ArxivSources(
            categories=("cs.IR",), query_terms=("retrieval",), lookback_days=8, min_request_interval_seconds=3
        ),
    )
    batch = run(fetcher.fetch(datetime(2026, 11, 1, tzinfo=UTC), 5))
    candidate = batch.items[0]
    assert candidate.arxiv_id == "2601.01234"
    assert candidate.doi == "10.1234/example"
    assert candidate.source.url == "https://arxiv.org/abs/2601.01234"
    assert candidate.source.retrieved_at == NOW
    assert batch.error_codes == ()


def test_arxiv_rejects_dtd():
    fetcher = ArxivFetcher(
        make_client(lambda request: httpx.Response(200, content=b"<!DOCTYPE feed><feed/>"), {"export.arxiv.org"}),
        ArxivSources(categories=(), query_terms=(), lookback_days=8, min_request_interval_seconds=3),
    )
    batch = run(fetcher.fetch(datetime(2026, 11, 1, tzinfo=UTC), 2))
    assert batch.items == ()
    assert batch.error_codes == ("xml_dtd_refused",)


def test_github_token_is_header_only_and_not_in_outputs():
    secret = "test-secret-token"
    body = json.dumps(
        {
            "items": [
                {
                    "full_name": "owner/project",
                    "description": "A repo",
                    "stargazers_count": 123,
                    "html_url": "https://github.com/owner/project",
                }
            ]
        }
    ).encode()
    captured = {}

    def handler(request):
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(200, content=body)

    client = make_client(handler, {"api.github.com"})
    fetcher = GithubFetcher(
        client, GithubSources(topics=("rag",), min_stars=10, lookback_days=8), token=SecretStr(secret)
    )
    batch = run(fetcher.fetch(datetime(2026, 11, 1, tzinfo=UTC), 3))
    assert captured["auth"] == f"Bearer {secret}"
    assert secret not in repr(fetcher)
    assert secret not in repr(batch)
    assert secret not in " ".join(batch.error_codes)
    assert batch.items[0].github_repo == "owner/project"
    assert batch.items[0].stars == 123
    assert batch.items[0].source.retrieved_at == NOW


def test_github_without_token_omits_auth_header():
    captured = {}

    def handler(request):
        captured.update(request.headers)
        return httpx.Response(200, json={"items": []})

    fetcher = GithubFetcher(
        make_client(handler, {"api.github.com"}), GithubSources(topics=(), min_stars=0, lookback_days=2)
    )
    assert run(fetcher.fetch(NOW, 1)).items == ()
    assert "authorization" not in captured


def test_github_ignores_env_token_without_argument(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "env-token-should-not-be-used")
    captured = {}

    def handler(request):
        captured.update(request.headers)
        return httpx.Response(200, json={"items": []})

    fetcher = GithubFetcher(
        make_client(handler, {"api.github.com"}), GithubSources(topics=(), min_stars=0, lookback_days=2)
    )
    assert run(fetcher.fetch(NOW, 1)).items == ()
    assert "authorization" not in captured


def test_arabic_atom_title_and_feed_failure_partial_results():
    # Arabic: retrieval systems
    arabic = "\u0646\u0638\u0645 \u0627\u0644\u0627\u0633\u062a\u0631\u062c\u0627\u0639"
    atom = (
        f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>{arabic}</title>'
        '<summary>Arabic entry</summary><link href="https://blog.example.org/ar"/>'
        "<updated>2026-11-29T00:00:00Z</updated></entry></feed>"
    ).encode()
    rss = (FIXTURES / "rss.xml").read_bytes()

    def handler(request):
        if request.url.host == "bad.example.org":
            return httpx.Response(500)
        return httpx.Response(200, content=atom if request.url.host == "atom.example.org" else rss)

    fetcher = FeedFetcher(
        make_client(handler, {"atom.example.org", "bad.example.org", "rss.example.org"}),
        FeedSources(
            allowlist=("https://bad.example.org/feed", "https://atom.example.org/feed", "https://rss.example.org/feed")
        ),
    )
    batch = run(fetcher.fetch(datetime(2026, 11, 1, tzinfo=UTC), 5))
    assert [item.title for item in batch.items] == [arabic, "Feed Story"]
    assert batch.items[0].source.retrieved_at == NOW
    assert batch.items[1].source.url == "https://example.org/story"
    assert batch.error_codes == ("http_error", "item_invalid")


@pytest.mark.parametrize(
    "body",
    [
        "<feed/>".encode("utf-16"),
        b"\xff\xfe\x00\x00<\x00\x00\x00",
        b"<feed>\x00</feed>",
    ],
)
def test_wide_or_nul_xml_is_refused_before_dtd_check(body):
    fetcher = ArxivFetcher(
        make_client(lambda request: httpx.Response(200, content=body), {"export.arxiv.org"}),
        ArxivSources(categories=(), query_terms=(), lookback_days=8, min_request_interval_seconds=3),
    )
    assert run(fetcher.fetch(datetime(2026, 11, 1, tzinfo=UTC), 2)).error_codes == ("xml_encoding_refused",)


def test_clean_text_strips_c0_c1_and_bidi_controls():
    dirty = "a\x00b\x07c\x7fd\x85e\x9ff\u202eg\u2066h\u200fi\u200ej\u2069k"
    assert clean_text(dirty, 100) == "abcdefghijk"
    assert clean_text("\u0646\u0638\u0645", 100) == "\u0646\u0638\u0645"


def test_github_item_with_foreign_html_url_is_skipped_and_per_page_capped():
    body = json.dumps(
        {
            "items": [
                {"full_name": "a/evil", "stargazers_count": 1, "html_url": "https://evil.example/a/evil"},
                {"full_name": "a/good", "stargazers_count": 2, "html_url": "https://github.com/a/good"},
            ]
        }
    ).encode()
    seen = {}

    def handler(request):
        seen["per_page"] = request.url.params["per_page"]
        return httpx.Response(200, content=body)

    fetcher = GithubFetcher(
        make_client(handler, {"api.github.com"}), GithubSources(topics=(), min_stars=0, lookback_days=2)
    )
    batch = run(fetcher.fetch(NOW, 500))
    assert seen["per_page"] == "100"
    assert [item.github_repo for item in batch.items] == ["a/good"]
    assert batch.error_codes == ("item_invalid",)


def test_arxiv_invalid_entries_are_skipped_and_reported_once(monkeypatch):
    from rag_foundry_scout.fetchers import arxiv as arxiv_module

    real_candidate = arxiv_module.Candidate

    def picky(**kwargs):
        if kwargs["title"] == "Rejected":
            raise ValueError("invalid")
        return real_candidate(**kwargs)

    monkeypatch.setattr(arxiv_module, "Candidate", picky)

    def entry(identifier, title):
        return f"<entry><id>https://arxiv.org/abs/{identifier}</id><title>{title}</title><summary>s</summary></entry>"

    body = (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        + entry("2601.00001", "Rejected")
        + entry("not-an-id", "Bad link")
        + entry("2601.00002", "   ")
        + entry("2601.00003", "Good")
        + "</feed>"
    ).encode()
    fetcher = ArxivFetcher(
        make_client(lambda request: httpx.Response(200, content=body), {"export.arxiv.org"}),
        ArxivSources(categories=(), query_terms=(), lookback_days=8, min_request_interval_seconds=3),
    )
    batch = run(fetcher.fetch(datetime(2026, 11, 1, tzinfo=UTC), 5))
    assert [item.arxiv_id for item in batch.items] == ["2601.00003"]
    assert batch.error_codes == ("item_invalid",)
