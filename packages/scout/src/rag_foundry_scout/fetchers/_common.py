"""Shared parsing and candidate normalization helpers."""

import codecs
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

from rag_foundry_scout.fetchers.http import GuardedFetchError

_WIDE_BOMS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE, codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)
_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f")


def xml_root(body: bytes) -> ET.Element:
    if body.startswith(_WIDE_BOMS) or b"\x00" in body:
        raise GuardedFetchError("xml_encoding_refused")
    lowered = body.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise GuardedFetchError("xml_dtd_refused")
    try:
        return ET.fromstring(body)
    except (ET.ParseError, ValueError, RecursionError):
        raise GuardedFetchError("xml_invalid") from None


def clean_text(value: str | None, limit: int) -> str:
    if not value:
        return ""
    cleaned = "".join(char for char in value if unicodedata.category(char) != "Cc" and char not in _BIDI)
    return cleaned.strip()[:limit]


def parsed_date(value: str | None) -> datetime | None:
    if not value:
        return None
    candidate = value.strip()
    try:
        parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def arxiv_id(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"(?:abs/)?([0-9]{4}\.[0-9]{4,5}|[a-z-]+/[0-9]{7})(?:v[0-9]+)?(?:$|[?#])", value)
    return match.group(1) if match else None
