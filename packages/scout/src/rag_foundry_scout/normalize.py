"""Deterministic identity keys for scout candidates and catalogue sources."""

import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from rag_foundry_scout.models import Candidate

_ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org"}
_DOI_HOSTS = {"doi.org", "dx.doi.org"}
_ARXIV_PATH = re.compile(r"^/(?:abs|pdf)/(.+?)(?:\.pdf)?/?$", re.IGNORECASE)
_ARXIV_VERSION = re.compile(r"v[0-9]+$", re.IGNORECASE)


def _arxiv_id(value: str) -> str | None:
    identifier = value.strip()
    if identifier.lower().startswith("arxiv:"):
        identifier = identifier[6:]
    identifier = identifier.removesuffix(".pdf")
    identifier = _ARXIV_VERSION.sub("", identifier)
    return identifier.casefold() or None


def _repo(value: str) -> str | None:
    text = value.strip()
    if "://" in text:
        parsed = urlsplit(text)
        if (parsed.hostname or "").casefold().removeprefix("www.") != "github.com":
            return None
        path = parsed.path
    else:
        path = text
    parts = [part for part in path.strip("/").split("/") if part]
    if len(parts) < 2:
        return None
    owner, repository = parts[:2]
    repository = repository.casefold().removesuffix(".git")
    if not owner or not repository:
        return None
    return f"{owner}/{repository}".casefold()


def _url_keys(value: str) -> set[str]:
    parsed = urlsplit(value.strip())
    if not parsed.scheme or not parsed.hostname:
        return set()
    host = parsed.hostname.casefold().removeprefix("www.")
    path = re.sub(r"/{2,}", "/", parsed.path)

    if host in _ARXIV_HOSTS:
        match = _ARXIV_PATH.match(path)
        if match:
            identifier = _arxiv_id(match.group(1))
            if identifier:
                return {f"arxiv:{identifier}"}

    result: set[str] = set()
    if host == "github.com":
        repository = _repo(value)
        if repository:
            result.add(f"gh:{repository}")

    if host in _DOI_HOSTS:
        doi = _doi_key(unquote(path.lstrip("/")))
        if doi:
            result.add(doi)

    query_params = parse_qsl(parsed.query, keep_blank_values=True)
    query = urlencode(sorted((key, val) for key, val in query_params if not key.casefold().startswith("utm_")))
    path = path.rstrip("/")
    normalized = urlunsplit(("https", host, path, query, ""))
    result.add(f"url:{normalized}")
    return result


def _doi_key(value: str) -> str | None:
    doi = value.strip()
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    doi = re.sub(r"^doi:", "", doi, flags=re.IGNORECASE)
    doi = doi.strip().casefold()
    return f"doi:{doi}" if doi else None


def _title_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    without_punctuation = "".join(char for char in normalized if not unicodedata.category(char).startswith("P"))
    collapsed = " ".join(without_punctuation.split())
    return f"title:{hashlib.sha256(collapsed.encode('utf-8')).hexdigest()}"


def keys_for_url(url: str | None) -> frozenset[str]:
    """Return URL and source-identifier keys; null catalogue sources have no keys."""
    if url is None or not url.strip():
        return frozenset()
    return frozenset(_url_keys(url))


def keys_for(candidate: Candidate) -> frozenset[str]:
    """Return stable URL, paper, repository and normalized-title keys for a candidate."""
    keys = set(keys_for_url(candidate.source.url))
    if candidate.arxiv_id:
        identifier = _arxiv_id(candidate.arxiv_id)
        if identifier:
            keys.add(f"arxiv:{identifier}")
    if candidate.doi:
        doi = _doi_key(candidate.doi)
        if doi:
            keys.add(doi)
    if candidate.github_repo:
        repository = _repo(candidate.github_repo)
        if repository:
            keys.add(f"gh:{repository}")
    keys.add(_title_key(candidate.title))
    return frozenset(keys)
