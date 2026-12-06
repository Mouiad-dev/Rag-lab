import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_links = _load("check_links")
build_lesson_index = _load("build_lesson_index")


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _failures(root: Path) -> list[tuple[str, int, str]]:
    _, failures = check_links.check_repo(root)
    return [(f.path, f.line, f.target) for f in failures]


def test_broken_file_link_is_reported(tmp_path: Path) -> None:
    _write(tmp_path, "a.md", "# A\n\nSee [gone](missing.md).\n")
    assert _failures(tmp_path) == [("a.md", 3, "missing.md")]


def test_broken_anchor_is_reported(tmp_path: Path) -> None:
    _write(tmp_path, "a.md", "# A\n\n[x](#nope)\n")
    _write(tmp_path, "b.md", "# Real\n\n[x](a.md#also-missing)\n")
    assert _failures(tmp_path) == [("a.md", 3, "#nope"), ("b.md", 3, "a.md#also-missing")]


def test_valid_arabic_heading_anchor_resolves(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "a.md",
        "# مقدمة\n\n## مرحبا بالعالم\n\n"
        "[raw](#مرحبا-بالعالم)\n"
        "[encoded](#%D9%85%D8%B1%D8%AD%D8%A8%D8%A7-%D8%A8%D8%A7%D9%84%D8%B9%D8%A7%D9%84%D9%85)\n"
        "[file](a.md#مقدمة)\n",
    )
    assert _failures(tmp_path) == []
    assert "مرحبا-بالعالم" in check_links.heading_slugs("## مرحبا بالعالم\n")


def test_duplicate_headings_get_numbered_anchors(tmp_path: Path) -> None:
    _write(tmp_path, "a.md", "## Notes\n\n## Notes\n\n[x](#notes-1)\n[y](#notes-2)\n")
    assert _failures(tmp_path) == [("a.md", 6, "#notes-2")]


def test_code_fences_and_inline_code_are_skipped(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "a.md",
        "# A\n\n```md\n[fenced](nope.md)\n```\n\n`[inline](nope2.md)`\n\n[ext](https://example.com/x)\n",
    )
    assert _failures(tmp_path) == []


def test_file_match_is_case_sensitive(tmp_path: Path) -> None:
    _write(tmp_path, "docs/Guide.md", "# Guide\n")
    _write(tmp_path, "a.md", "[ok](docs/Guide.md)\n[bad](docs/guide.md)\n")
    assert _failures(tmp_path) == [("a.md", 2, "docs/guide.md")]


def test_index_lists_all_72_catalogue_ids() -> None:
    catalogue = json.loads((ROOT / "config" / "techniques.json").read_text(encoding="utf-8"))
    ids = [t["id"] for t in catalogue["techniques"]]
    assert len(ids) == 72 and len(set(ids)) == 72
    text = build_lesson_index.build()
    listed = [line.split("|")[1].strip() for line in text.splitlines() if line.startswith("| ") and line[2:3] in "CR"]
    assert sorted(listed) == sorted(ids)
    lessons, _ = build_lesson_index.scan_lessons()
    assert text.count("no lesson yet") == len(ids) - len(lessons)


def test_index_check_passes_for_committed_file() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_lesson_index.py"), "--check"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_repository_markdown_links_are_valid() -> None:
    count, failures = check_links.check_repo(ROOT)
    assert count > 0
    assert failures == [], [f"{f.path}:{f.line}: {f.target}" for f in failures]
