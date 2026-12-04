"""Web fallback privacy gate (ADR-0024).

A web search can only happen through `WebGate`. The gate is off by default, `source_only` never calls
out, and an enabled call sends only a minimised query built from the question's own words (never
from retrieved passages) with private terms, numbers, identifiers, e-mails and URLs removed. Decisions
carry hashes and counts, never query text. A SHA-256 of a short query is a correlation handle, not
anonymity (ADR-0024).
"""

import asyncio
import hashlib
import re
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field
from rag_foundry_indexing.query_transform import _AR_PREFIX, _digit_ascii
from rag_foundry_providers.web_search import WebSearch

_TATWEEL = "\u0640"
_AL = "\u0627\u0644"
_LI_AL = "\u0644\u0644"
_EMAIL_RE = re.compile(r"\S+@\S+\.\S+")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?:19|20)\d\d")
_HEX_RE = re.compile(r"[0-9a-f]{16,}")
_EN_STOP = frozenset(
    "a an and are as at be by do does for from how in is it of on or the to was were what when "
    "where which who whom whose why with this that these those".split()
)
_AR_STOP = frozenset(
    {
        "\u0641\u064a",
        "\u0645\u0646",
        "\u0639\u0644\u0649",
        "\u0625\u0644\u0649",
        "\u0639\u0646",
        "\u0645\u0627",
        "\u0647\u0648",
        "\u0647\u064a",
        "\u0647\u0630\u0627",
        "\u0647\u0630\u0647",
        "\u0630\u0644\u0643",
        "\u0627\u0644\u062a\u064a",
        "\u0627\u0644\u0630\u064a",
        "\u0643\u0627\u0646",
        "\u0645\u0627\u0630\u0627",
        "\u0643\u064a\u0641",
        "\u0647\u0644",
    }
)
_STOP = _EN_STOP | _AR_STOP


def utc_now() -> datetime:
    return datetime.now(UTC)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class WebFallbackPolicy(_Frozen):
    web_fallback: bool = False
    mode: Literal["source_only", "enriched"] = "source_only"
    private_terms: tuple[str, ...] = ()
    max_terms: int = Field(default=8, ge=2, le=12)
    min_terms: int = Field(default=2, ge=1, le=4)
    max_chars: int = Field(default=200, ge=40, le=300)
    max_results: int = Field(default=3, ge=1, le=5)
    timeout_s: float = Field(default=10, ge=1, le=30)

    @property
    def allows_call(self) -> bool:
        return self.web_fallback and self.mode == "enriched"


class MinimisedQuery(_Frozen):
    text: str
    term_count: int
    dropped: dict[str, int]
    query_sha256: str | None
    blocked: Literal["query_too_private"] | None = None


def _clean(value: str) -> str:
    value = unicodedata.normalize("NFC", value)
    return "".join(ch for ch in value if ch != _TATWEEL and unicodedata.category(ch) != "Cf")


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or unicodedata.category(ch).startswith("M")


def _tokens(value: str) -> list[str]:
    out: list[str] = []
    current: list[str] = []
    for ch in value:
        if _is_word_char(ch):
            current.append(ch)
        elif current:
            out.append("".join(current))
            current = []
    if current:
        out.append("".join(current))
    return out


def _keys(token: str) -> frozenset[str]:
    """Match keys for a token: itself, without one prefix letter, without `AL`, both, and without
    `LI+AL`. Two words match when their key sets intersect; over-matching is the safe direction."""
    value = token.casefold()
    bases = {value}
    if value[:1] in _AR_PREFIX and len(value) > 1:
        bases.add(value[1:])
    if value.startswith(_LI_AL) and len(value) > len(_LI_AL):
        bases.add(value[len(_LI_AL) :])
    keys = set(bases)
    for base in bases:
        if base.startswith(_AL) and len(base) > len(_AL):
            keys.add(base[len(_AL) :])
    return frozenset(keys)


def _has_nd(token: str) -> bool:
    return any(unicodedata.category(ch) == "Nd" for ch in token)


def _category(token: str) -> str | None:
    folded = token.casefold()
    if folded in _STOP or _keys(token) & _STOP:
        return "stopword"
    has_digit = _has_nd(token)
    has_letter = any(ch.isalpha() for ch in token)
    if has_digit and has_letter:
        return "identifier"
    if _HEX_RE.fullmatch(folded):
        return "identifier"
    if has_digit:
        return None if _YEAR_RE.fullmatch(_digit_ascii(token)) else "digits"
    return None


def minimise_web_query(question: str, policy: WebFallbackPolicy) -> MinimisedQuery:
    dropped: dict[str, int] = {}

    def count(name: str, n: int = 1) -> None:
        if n:
            dropped[name] = dropped.get(name, 0) + n

    text = _clean(question)
    text, n = _EMAIL_RE.subn(" ", text)
    count("email", n)
    text, n = _URL_RE.subn(" ", text)
    count("url", n)
    tokens = _tokens(text)
    keys = [_keys(tok) for tok in tokens]
    removed = [False] * len(tokens)
    for term in policy.private_terms:
        term_keys = [_keys(tok) for tok in _tokens(_clean(term))]
        size = len(term_keys)
        if not size:
            continue
        i = 0
        while i + size <= len(tokens):
            if all(keys[i + j] & term_keys[j] for j in range(size)):
                for j in range(i, i + size):
                    removed[j] = True
                count("private_term")
                i += size
            else:
                i += 1
    kept: list[str] = []
    seen: set[str] = set()
    for tok, gone in zip(tokens, removed, strict=True):
        if gone:
            continue
        reason = _category(tok)
        if reason:
            count(reason)
            continue
        folded = tok.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        kept.append(tok)
    kept = kept[: policy.max_terms]
    while kept and len(" ".join(kept)) > policy.max_chars:
        kept.pop()
    if len(kept) < policy.min_terms:
        return MinimisedQuery(
            text="",
            term_count=len(kept),
            dropped=dropped,
            query_sha256=None,
            blocked="query_too_private",
        )
    query = " ".join(kept)
    return MinimisedQuery(
        text=query,
        term_count=len(kept),
        dropped=dropped,
        query_sha256=hashlib.sha256(query.encode("utf-8")).hexdigest(),
    )


class SanitisedWebResult(_Frozen):
    rank: int = Field(ge=1)
    url: str
    title: str
    snippet: str
    published_at: datetime | None
    provider_id: str
    retrieved_at: datetime


class WebDecision(_Frozen):
    reason: Literal["disabled", "source_only", "no_adapter", "query_too_private", "sent", "error"]
    sent: bool = False
    query_sha256: str | None = None
    term_count: int = 0
    dropped: dict[str, int] = Field(default_factory=dict)
    provider_id: str | None = None
    result_count: int = 0


def _strip_text(value: str) -> str:
    out: list[str] = []
    for ch in value:
        cat = unicodedata.category(ch)
        if ch in "\t\r\n":
            out.append(" ")
        elif cat in ("Cc", "Cf"):
            continue
        else:
            out.append(ch)
    return "".join(out).strip()


def _clean_url(url: str) -> str | None:
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    clean = urlunsplit((parts.scheme.lower(), netloc, parts.path, parts.query, ""))
    if any(unicodedata.category(ch) in ("Cc", "Cf") or ch.isspace() for ch in clean):
        return None
    return clean if len(clean) <= 2048 else None


class WebGate:
    def __init__(
        self,
        search: WebSearch | None,
        policy: WebFallbackPolicy,
        *,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._search = search
        self._policy = policy
        self._now = now

    async def search(self, question: str) -> tuple[WebDecision, tuple[SanitisedWebResult, ...]]:
        policy = self._policy
        if not policy.web_fallback:
            return WebDecision(reason="disabled"), ()
        if policy.mode != "enriched":
            return WebDecision(reason="source_only"), ()
        if self._search is None:
            return WebDecision(reason="no_adapter"), ()
        query = minimise_web_query(question, policy)
        base = {
            "query_sha256": query.query_sha256,
            "term_count": query.term_count,
            "dropped": query.dropped,
        }
        if query.blocked:
            return WebDecision(reason="query_too_private", **base), ()
        provider_id = self._search.provider_id
        try:
            response = await asyncio.wait_for(
                self._search.search(query.text, max_results=policy.max_results),
                timeout=policy.timeout_s,
            )
        except Exception:  # noqa: BLE001 - content-free by design; one attempt, no retry
            return WebDecision(reason="error", sent=True, provider_id=provider_id, **base), ()
        results = self._sanitise(response.results, response.provider_id)
        return (
            WebDecision(
                reason="sent",
                sent=True,
                provider_id=response.provider_id,
                result_count=len(results),
                **base,
            ),
            results,
        )

    def _sanitise(self, raw, provider_id: str) -> tuple[SanitisedWebResult, ...]:
        retrieved_at = self._now()
        out: list[SanitisedWebResult] = []
        seen: set[str] = set()
        for item in sorted(raw, key=lambda r: r.rank):
            url = _clean_url(item.url)
            if url is None or url in seen:
                continue
            seen.add(url)
            out.append(
                SanitisedWebResult(
                    rank=len(out) + 1,
                    url=url,
                    title=_strip_text(item.title)[:300],
                    snippet=_strip_text(item.snippet)[:2000],
                    published_at=item.published_at,
                    provider_id=provider_id,
                    retrieved_at=retrieved_at,
                )
            )
            if len(out) >= self._policy.max_results:
                break
        return tuple(out)
