#!/usr/bin/env python3
"""Check relative links and heading anchors in tracked Markdown files, offline.

Usage:
    python scripts/check_links.py

Checks `[text](target)` links whose target is a relative path (the file must exist,
matched case-sensitively) and `#anchor` parts (matched against GitHub-style heading
slugs of the target Markdown file). External schemes (http:, https:, mailto:, ...)
are skipped, as are links inside fenced code blocks and inline code spans.
Standard library only; no network access.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
FALLBACK_SKIP = {".git", "node_modules", ".venv", ".claude"}
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
LINK_RE = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]*)>?(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
MD_LINK_IN_HEADING_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")


class Failure(NamedTuple):
    path: str
    line: int
    target: str


def markdown_files(root: Path) -> list[Path]:
    """Tracked Markdown files via git; fall back to a directory walk without git."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--", "*.md"],
            capture_output=True,
            check=False,
        )
    except OSError:
        result = None
    if result is not None and result.returncode == 0:
        names = [n for n in result.stdout.decode("utf-8").split("\0") if n]
        return sorted(p for p in (root / n for n in names) if p.is_file())
    files = []
    for path in root.rglob("*.md"):
        if FALLBACK_SKIP.intersection(path.relative_to(root).parts[:-1]):
            continue
        if path.is_file():
            files.append(path)
    return sorted(files)


def github_slug(heading: str) -> str:
    """GitHub heading slug: lowercase, drop punctuation, spaces to hyphens.

    Letters, digits, combining marks (for example Arabic harakat), hyphens and
    underscores are kept. Inline links and code markers are reduced to their text first.
    """
    text = MD_LINK_IN_HEADING_RE.sub(r"\1", heading).replace("`", "").replace("*", "")
    kept = []
    for ch in text.lower():
        if ch in "-_":
            kept.append(ch)
        elif ch == " " or ch == "\t":
            kept.append("-")
        elif ch.isalnum() or unicodedata.category(ch).startswith("M"):
            kept.append(ch)
    return "".join(kept)


def _fence_lines(text: str):
    """Yield (lineno, line, in_code) for every line; fence markers count as code."""
    fence: tuple[str, int] | None = None
    for lineno, line in enumerate(text.split("\n"), 1):
        match = FENCE_RE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = (marker[0], len(marker))
                yield lineno, line, True
                continue
            if marker[0] == fence[0] and len(marker) >= fence[1] and not match.group(2).strip():
                fence = None
            yield lineno, line, True
            continue
        yield lineno, line, fence is not None


def heading_slugs(text: str) -> set[str]:
    """All anchors a Markdown document exposes, with GitHub duplicate suffixes (-1, -2)."""
    seen: dict[str, int] = {}
    slugs: set[str] = set()
    for _, line, in_code in _fence_lines(text):
        if in_code:
            continue
        match = HEADING_RE.match(line)
        if not match:
            continue
        base = github_slug(match.group(2))
        if not base:
            continue
        slug = base
        if slug in seen:
            n = seen[base]
            while True:
                n += 1
                slug = f"{base}-{n}"
                if slug not in seen:
                    break
            seen[base] = n
        seen[slug] = 0
        slugs.add(slug)
    return slugs


def exact_exists(candidate: Path, root: Path) -> bool:
    """True only if every path component exists with exactly this case (Windows-safe)."""
    try:
        rel = Path(os.path.normpath(candidate)).relative_to(Path(os.path.normpath(root)))
    except ValueError:
        return False
    current = Path(os.path.normpath(root))
    for part in rel.parts:
        try:
            names = os.listdir(current)
        except OSError:
            return False
        if part not in names:
            return False
        current = current / part
    return True


class LinkChecker:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._slugs: dict[str, set[str]] = {}

    def _anchors(self, md: Path) -> set[str]:
        key = os.path.normpath(md)
        if key not in self._slugs:
            text = md.read_text(encoding="utf-8", errors="replace")
            self._slugs[key] = heading_slugs(text)
        return self._slugs[key]

    def target_ok(self, md: Path, target: str) -> bool:
        path_part, _, anchor = target.partition("#")
        path_part = unquote(path_part)
        anchor = unquote(anchor)
        if path_part == "":
            dest = md
        else:
            base = self.root if path_part.startswith("/") else md.parent
            dest = base / path_part.lstrip("/")
            if not exact_exists(dest, self.root):
                return False
        if not anchor or dest.is_dir() or dest.suffix != ".md":
            return True
        return anchor in self._anchors(dest)

    def check_file(self, md: Path) -> list[Failure]:
        rel = md.relative_to(self.root).as_posix()
        text = md.read_text(encoding="utf-8", errors="replace")
        failures: list[Failure] = []
        for lineno, line, in_code in _fence_lines(text):
            if in_code:
                continue
            for match in LINK_RE.finditer(INLINE_CODE_RE.sub("", line)):
                target = match.group(1)
                if not target or SCHEME_RE.match(target):
                    continue
                if not self.target_ok(md, target):
                    failures.append(Failure(rel, lineno, target))
        return failures


def check_repo(root: Path = ROOT) -> tuple[int, list[Failure]]:
    checker = LinkChecker(root)
    files = markdown_files(root)
    failures: list[Failure] = []
    for md in files:
        failures.extend(checker.check_file(md))
    return len(files), failures


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    count, failures = check_repo(ROOT)
    for failure in failures:
        print(f"{failure.path}:{failure.line}: {failure.target}")
    if failures:
        print(f"FAIL: {len(failures)} broken link(s) or anchor(s) in {count} Markdown files")
        return 1
    print(f"PASS: links and anchors OK in {count} Markdown files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
