"""apps/web sources must be pure ASCII (Arabic only as JSON unicode escapes)."""

import json
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "apps" / "web"


def _files():
    yield WEB / "index.html"
    for path in sorted((WEB / "src").rglob("*")):
        if path.is_file() and "node_modules" not in path.parts:
            yield path


def test_web_sources_are_ascii() -> None:
    checked = 0
    for path in _files():
        data = path.read_bytes()
        bad = [b for b in data if b > 127]
        assert not bad, f"{path} has non-ASCII bytes"
        checked += 1
    assert checked > 0


def test_arabic_locale_is_arabic_block_not_mojibake() -> None:
    values = json.loads((WEB / "src" / "i18n" / "locales" / "ar.json").read_text("utf-8"))
    non_ascii = [c for v in values.values() for c in v if ord(c) > 127]
    assert non_ascii, "ar.json has no Arabic letters"
    # Arabic letters plus the Arabic quote marks U+00AB/U+00BB; mojibake lead chars (U+00D8/U+00D9) stay forbidden.
    assert all(0x0600 <= ord(c) <= 0x06FF or ord(c) in (0xAB, 0xBB) for c in non_ascii)
