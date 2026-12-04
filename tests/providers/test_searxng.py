import asyncio

import httpx
import pytest
from rag_foundry_answering.web_policy import WebFallbackPolicy, WebGate
from rag_foundry_providers.adapters.searxng import SearxngWebSearch
from rag_foundry_providers.errors import ProviderCallError


def test_maps_fields_caps_results_and_passes_non_http_url_through():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://news.example/story",
                        "title": "Example headline",
                        "content": "Example summary",
                        "publishedDate": "2026-11-26T09:30:00+00:00",
                        "engine": "fixture-extra",
                    },
                    {
                        "url": "javascript:alert(1)",
                        "title": "Second headline",
                        "content": "Second summary",
                        "publishedDate": "not-a-date",
                    },
                    {"url": "https://third.example/story", "title": "Third", "content": "Third"},
                    {"title": "Missing URL is skipped"},
                ]
            },
        )

    result = asyncio.run(
        SearxngWebSearch("http://localhost:8888", transport=httpx.MockTransport(respond)).search(
            "weather today", max_results=2
        )
    )

    assert result.provider_id == "searxng"
    assert len(result.results) == 2
    assert result.results[0].url == "https://news.example/story"
    assert result.results[0].title == "Example headline"
    assert result.results[0].snippet == "Example summary"
    assert result.results[0].published_at.isoformat() == "2026-11-26T09:30:00+00:00"
    assert result.results[0].rank == 1
    assert result.results[1].url == "javascript:alert(1)"
    assert result.results[1].title == "Second headline"
    assert result.results[1].snippet == "Second summary"
    assert result.results[1].published_at is None
    assert result.results[1].rank == 2
    assert len(requests) == 1


def test_request_contains_only_query_and_json_format():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"results": []})

    asyncio.run(
        SearxngWebSearch("http://localhost:8888", transport=httpx.MockTransport(respond)).search(
            "only this query", max_results=5
        )
    )

    assert len(requests) == 1
    assert requests[0].url.path == "/search"
    assert requests[0].url.params.multi_items() == [("q", "only this query"), ("format", "json")]


def test_timeout_is_content_free_and_makes_one_attempt():
    canary = "private-canary-9c2f"
    requests = []

    def timeout(request):
        requests.append(request)
        raise httpx.ReadTimeout(canary, request=request)

    with pytest.raises(ProviderCallError) as caught:
        asyncio.run(
            SearxngWebSearch("http://localhost:8888", transport=httpx.MockTransport(timeout)).search(
                canary, max_results=5
            )
        )

    assert caught.value.reason == "timeout"
    assert canary not in str(caught.value)
    assert "http://localhost:8888" not in str(caught.value)
    assert canary not in repr(caught.value)
    assert "http://localhost:8888" not in repr(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert len(requests) == 1


def _assert_content_free_error(error, canary):
    assert canary not in str(error)
    assert canary not in repr(error)
    assert "http://localhost:8888" not in repr(error)
    assert error.__cause__ is None
    assert error.__context__ is None


@pytest.mark.parametrize(
    ("case", "reason", "status"),
    [
        ("connect", "connection", None),
        ("invalid_json", "bad_response", 200),
        ("server_error", "bad_response", 500),
    ],
)
def test_errors_do_not_retain_canary_or_request_context(case, reason, status):
    canary = "private-canary-f71a"

    def respond(request):
        if case == "connect":
            raise httpx.ConnectError(canary, request=request)
        if case == "invalid_json":
            return httpx.Response(status, text=f"not json: {canary}")
        return httpx.Response(status, text=f"server error: {canary}")

    with pytest.raises(ProviderCallError) as caught:
        asyncio.run(
            SearxngWebSearch("http://localhost:8888", transport=httpx.MockTransport(respond)).search(
                canary, max_results=5
            )
        )

    assert caught.value.reason == reason
    assert caught.value.status == status
    _assert_content_free_error(caught.value, canary)


@pytest.mark.parametrize(
    ("body", "expected_reason"),
    [
        ({}, None),
        ({"results": "not a list"}, None),
        ([{"url": "https://example.test"}], "bad_response"),
        ({"results": ["not an object", {"url": "https://example.test"}]}, None),
    ],
    ids=["missing-results", "results-not-list", "top-level-not-object", "skip-non-object-item"],
)
def test_defensive_result_parsing(body, expected_reason):
    def respond(_request):
        return httpx.Response(200, json=body)

    search = SearxngWebSearch("http://localhost:8888", transport=httpx.MockTransport(respond))
    if expected_reason is not None:
        with pytest.raises(ProviderCallError) as caught:
            asyncio.run(search.search("sample query", max_results=5))
        assert caught.value.reason == expected_reason
        return

    response = asyncio.run(search.search("sample query", max_results=5))
    if body.get("results") and isinstance(body["results"], list):
        assert [item.url for item in response.results] == ["https://example.test"]
    else:
        assert response.results == ()


def test_not_found_maps_to_bad_response():
    def respond(_request):
        return httpx.Response(404)

    search = SearxngWebSearch("http://localhost:8888", transport=httpx.MockTransport(respond))
    with pytest.raises(ProviderCallError) as caught:
        asyncio.run(search.search("sample query", max_results=5))

    assert caught.value.reason == "bad_response"
    assert caught.value.status == 404


def test_web_gate_drops_javascript_url_from_searxng_output():
    def respond(_request):
        return httpx.Response(200, json={"results": [{"url": "javascript:alert(1)"}]})

    adapter = SearxngWebSearch("http://localhost:8888", transport=httpx.MockTransport(respond))
    gate = WebGate(adapter, WebFallbackPolicy(web_fallback=True, mode="enriched"))
    decision, results = asyncio.run(gate.search("latest weather forecast"))

    assert decision.reason == "sent" and results == ()
