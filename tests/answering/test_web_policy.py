import asyncio
import json
import unicodedata
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from rag_foundry_answering import web_policy
from rag_foundry_answering.web_policy import (
    WebFallbackPolicy,
    WebGate,
    _clean,
    _tokens,
    minimise_web_query,
)
from rag_foundry_providers.web_search import FakeWebSearch, WebResult, WebSearchResponse

NOW = datetime(2026, 11, 27, tzinfo=UTC)
# Arabic words (escapes only): project, the project, report, budget, company, bank
AR_PROJECT = "\u0645\u0634\u0631\u0648\u0639"
AR_THE_PROJECT = "\u0627\u0644\u0645\u0634\u0631\u0648\u0639"
AR_REPORT = "\u062a\u0642\u0631\u064a\u0631"
AR_BUDGET = "\u0645\u064a\u0632\u0627\u0646\u064a\u0629"
AR_COMPANY = "\u0634\u0631\u0643\u0629"
AR_WHAT = "\u0645\u0627\u0630\u0627"
AR_IN = "\u0641\u064a"
AR_DIGITS = "\u0661\u0662\u0663\u0664\u0665"
AR_YEAR = "\u0662\u0660\u0662\u0664"
ENTERED = WebFallbackPolicy(web_fallback=True, mode="enriched")


def test_arabic_constants_are_arabic_letters() -> None:
    for word in (AR_PROJECT, AR_THE_PROJECT, AR_REPORT, AR_BUDGET, AR_COMPANY, AR_WHAT, AR_IN):
        assert all(unicodedata.name(ch).startswith("ARABIC LETTER") for ch in word)
    assert all(unicodedata.category(ch) == "Nd" for ch in AR_DIGITS + AR_YEAR)


def _check_property(question: str, q: web_policy.MinimisedQuery) -> None:
    cleaned = set(_tokens(_clean(question)))
    assert set(q.text.split()) <= cleaned


def test_policy_bounds_and_defaults() -> None:
    p = WebFallbackPolicy()
    assert (p.web_fallback, p.mode, p.max_terms, p.min_terms, p.max_chars) == (
        False,
        "source_only",
        8,
        2,
        200,
    )
    assert not p.allows_call
    assert not WebFallbackPolicy(web_fallback=True).allows_call
    assert not WebFallbackPolicy(mode="enriched").allows_call
    assert ENTERED.allows_call
    for bad in ({"max_terms": 1}, {"min_terms": 5}, {"max_chars": 39}, {"max_results": 6}, {"timeout_s": 31}):
        with pytest.raises(ValidationError):
            WebFallbackPolicy(**bad)


def test_email_url_phone_year_id_en() -> None:
    question = (
        "What is the refund policy mail bob@corp.com see https://corp.com/x call +1 555 123 4567 "
        "in 2024 ticket ab12cd34 hash deadbeefdeadbeef00"
    )
    q = minimise_web_query(question, ENTERED)
    assert q.text == "refund policy mail see call 2024 ticket hash"
    assert q.dropped["email"] == 1
    assert q.dropped["url"] == 1
    assert q.dropped["digits"] == 4
    assert q.dropped["identifier"] == 2
    assert q.dropped["stopword"] == 4  # what is the in
    _check_property(question, q)


def test_email_url_phone_year_id_ar() -> None:
    question = (
        f"{AR_WHAT} {AR_BUDGET} {AR_REPORT} bob@corp.com https://corp.com {AR_DIGITS} {AR_YEAR} {AR_COMPANY}12 {AR_IN}"
    )
    q = minimise_web_query(question, ENTERED)
    assert q.text == f"{AR_BUDGET} {AR_REPORT} {AR_YEAR}"
    assert q.dropped == {"email": 1, "url": 1, "stopword": 2, "digits": 1, "identifier": 1}
    assert q.term_count == 3
    _check_property(question, q)


def test_multiword_private_term_en() -> None:
    q = minimise_web_query(
        "budget of Project Falcon and Project Falcon launch plan Falcon Project Plan",
        WebFallbackPolicy(web_fallback=True, mode="enriched", private_terms=("project falcon",)),
    )
    assert q.dropped["private_term"] == 2
    assert q.text == "budget launch plan Falcon Project"


def test_arabic_private_term_with_prefix_and_al() -> None:
    policy = WebFallbackPolicy(web_fallback=True, mode="enriched", private_terms=(AR_THE_PROJECT,))
    for form in (AR_THE_PROJECT, "\u0648" + AR_THE_PROJECT, "\u0628" + AR_THE_PROJECT, AR_PROJECT):
        question = f"{AR_BUDGET} {form} {AR_REPORT}"
        q = minimise_web_query(question, policy)
        assert q.dropped == {"private_term": 1}, form
        assert q.text == f"{AR_BUDGET} {AR_REPORT}"
        _check_property(question, q)


def test_zero_width_and_tatweel_inside_private_term() -> None:
    policy = WebFallbackPolicy(
        web_fallback=True,
        mode="enriched",
        private_terms=("Acme\u200b Corp", AR_PROJECT[:2] + "\u0640" + AR_PROJECT[2:]),
    )
    q = minimise_web_query(f"Acme Corp budget report {AR_PROJECT} {AR_REPORT}", policy)
    assert q.dropped == {"private_term": 2}
    assert q.text == f"budget report {AR_REPORT}"
    # the zero-width mark inside the question word is removed too
    q2 = minimise_web_query("Ac\u200bme Corp budget report", policy)
    assert q2.dropped == {"private_term": 1}
    assert q2.text == "budget report"


def test_nd_digits_dropped_except_year() -> None:
    q = minimise_web_query(f"price {AR_DIGITS} 123 \u0967\u0968 2025 1850 {AR_YEAR} report", ENTERED)
    assert q.text == f"price 2025 {AR_YEAR} report"
    assert q.dropped["digits"] == 4  # Arabic-Indic, 123, Devanagari, 1850
    assert "2025" in q.text.split() and AR_YEAR in q.text.split()
    assert "1850" not in q.text.split()


def test_dedupe_order_and_caps() -> None:
    words = " ".join(f"word{chr(97 + i) * 3}" for i in range(12))
    q = minimise_web_query("alpha beta ALPHA gamma " + words, ENTERED)
    assert q.text.split()[:3] == ["alpha", "beta", "gamma"]
    assert q.term_count == 8
    tight = WebFallbackPolicy(web_fallback=True, mode="enriched", max_chars=40, max_terms=12)
    q2 = minimise_web_query(" ".join(["abcdefghij"] * 1 + [f"w{c}zzzzzzzzz" for c in "abcdefgh"]), tight)
    assert len(q2.text) <= 40


def test_too_few_terms_blocked() -> None:
    q = minimise_web_query("what is 12345 the", ENTERED)
    assert q.blocked == "query_too_private"
    assert q.text == ""
    assert q.query_sha256 is None


def _gate(policy: WebFallbackPolicy, fake: FakeWebSearch | None) -> WebGate:
    return WebGate(fake, policy, now=lambda: NOW)


def _spy(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def spy(question: str, policy: WebFallbackPolicy) -> None:
        calls.append(question)
        raise AssertionError("minimiser must not run")

    monkeypatch.setattr(web_policy, "minimise_web_query", spy)
    return calls


@pytest.mark.parametrize(
    ("policy", "reason"),
    [
        (WebFallbackPolicy(), "disabled"),
        (WebFallbackPolicy(mode="enriched"), "disabled"),
        (WebFallbackPolicy(web_fallback=True), "source_only"),
        (WebFallbackPolicy(web_fallback=True, mode="source_only"), "source_only"),
    ],
)
def test_disabled_and_source_only_build_no_query(
    monkeypatch: pytest.MonkeyPatch, policy: WebFallbackPolicy, reason: str
) -> None:
    calls = _spy(monkeypatch)
    fake = FakeWebSearch()
    decision, results = asyncio.run(_gate(policy, fake).search("refund policy details"))
    assert (decision.reason, decision.sent, results) == (reason, False, ())
    assert fake.received == []
    assert calls == []


def test_no_adapter_builds_no_query(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _spy(monkeypatch)
    decision, _ = asyncio.run(_gate(ENTERED, None).search("refund policy details"))
    assert decision.reason == "no_adapter"
    assert calls == []


def test_enriched_sends_exactly_the_minimised_query() -> None:
    question = "What is the refund policy for Project Falcon 2024 bob@corp.com"
    policy = WebFallbackPolicy(web_fallback=True, mode="enriched", private_terms=("Project Falcon",))
    expected = minimise_web_query(question, policy)
    fake = FakeWebSearch({expected.text: (WebResult(url="https://example.org/r", title="T", snippet="S", rank=1),)})
    decision, results = asyncio.run(_gate(policy, fake).search(question))
    assert fake.received == [(expected.text, policy.max_results)]
    assert expected.text == "refund policy 2024"
    assert decision.reason == "sent" and decision.sent
    assert decision.query_sha256 == expected.query_sha256
    assert decision.result_count == 1
    assert results[0].retrieved_at == NOW and results[0].provider_id == "fake-web"
    dumped = decision.model_dump_json()
    for canary in ("Falcon", "bob@corp.com", "refund", "policy"):
        assert canary not in dumped


def test_too_private_makes_no_call() -> None:
    fake = FakeWebSearch()
    decision, results = asyncio.run(_gate(ENTERED, fake).search("what is 12345 the"))
    assert decision.reason == "query_too_private" and not decision.sent
    assert results == () and fake.received == []
    assert decision.query_sha256 is None


class _Boom:
    provider_id = "boom"

    def __init__(self, exc: BaseException | None, delay: float = 0) -> None:
        self.exc, self.delay, self.calls = exc, delay, 0

    async def search(self, query: str, *, max_results: int) -> WebSearchResponse:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        raise self.exc  # type: ignore[misc]


def test_error_and_timeout_are_single_attempt_and_content_free() -> None:
    canary = "SECRETCANARY"
    boom = _Boom(RuntimeError(canary))
    decision, results = asyncio.run(WebGate(boom, ENTERED).search("refund policy details"))
    assert boom.calls == 1 and results == ()
    assert decision.reason == "error"
    assert canary not in decision.model_dump_json()
    slow = _Boom(None, delay=5)
    policy = WebFallbackPolicy(web_fallback=True, mode="enriched", timeout_s=1)
    decision, results = asyncio.run(WebGate(slow, policy).search("refund policy details"))
    assert slow.calls == 1 and decision.reason == "error" and results == ()
    json.loads(decision.model_dump_json())


def _raw(rank: int, url: str, title: str = "t", snippet: str = "s") -> WebResult:
    return WebResult.model_construct(url=url, title=title, snippet=snippet, published_at=None, rank=rank)


def test_sanitising_results() -> None:
    raw = (
        _raw(1, "javascript:alert(1)"),
        _raw(2, "https:///nohost"),
        _raw(3, "ftp://example.org/f"),
        _raw(4, "https://user:pw@example.org/a?q=1"),
        _raw(5, "https://example.org/a?q=1", title="dup"),
        _raw(6, "https://example.org/b", title="ti\x00tle\u200b\nx", snippet="sn\x07ip"),
        _raw(7, "https://example.org/c"),
        _raw(8, "https://example.org/d"),
        _raw(9, "https://example.org/e"),
    )
    query = minimise_web_query("refund policy details", ENTERED).text
    fake = FakeWebSearch({query: raw})
    decision, results = asyncio.run(_gate(ENTERED, fake).search("refund policy details"))
    assert [r.url for r in results] == [
        "https://example.org/a?q=1",
        "https://example.org/b",
        "https://example.org/c",
    ]
    assert [r.rank for r in results] == [1, 2, 3]
    assert results[1].title == "title x"
    assert results[1].snippet == "snip"
    assert "pw" not in "".join(r.url for r in results)
    assert decision.result_count == 3


@pytest.mark.parametrize("word", ["\u0628\u0646\u0643", "\u0648\u062b\u064a\u0642\u0629"])
def test_private_term_starting_with_a_clitic_letter_matches_every_form(word: str) -> None:
    al, lilal, waw = "\u0627\u0644", "\u0644\u0644", "\u0648"
    forms = [word, al + word, waw + word, waw + al + word, lilal + word]
    for private in (word, al + word):
        policy = WebFallbackPolicy(web_fallback=True, mode="enriched", private_terms=(private,))
        for form in forms:
            question = f"{AR_BUDGET} {form} {AR_REPORT}"
            q = minimise_web_query(question, policy)
            assert q.dropped == {"private_term": 1}, (private, form)
            assert q.text == f"{AR_BUDGET} {AR_REPORT}"
            assert form not in q.text


def test_unrelated_arabic_words_are_kept_next_to_a_private_term() -> None:
    policy = WebFallbackPolicy(web_fallback=True, mode="enriched", private_terms=("\u0628\u0646\u0643",))
    q = minimise_web_query(f"{AR_BUDGET} {AR_REPORT} {AR_COMPANY} {AR_THE_PROJECT}", policy)
    assert q.dropped == {}
    assert q.term_count == 4


def test_long_hex_word_is_an_identifier() -> None:
    q = minimise_web_query("refund policy deadbeefdeadbeef", ENTERED)
    assert q.text == "refund policy"
    assert q.dropped == {"identifier": 1}
