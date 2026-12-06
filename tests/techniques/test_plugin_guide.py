"""Walk the 'Add your first plugin' guide: build the plugin from its marked blocks, offline."""

import importlib
import re
import sys
import tomllib
from pathlib import Path

import pytest
from rag_foundry_techniques import (
    ChunkInput,
    TechniqueError,
    TechniqueRegistry,
    TextBlock,
    check_chunker_run,
    discover_plugins,
    load_catalogue,
)

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "techniques" / "PLUGINS.md"
CATALOGUE = ROOT / "config" / "techniques.json"
MARKERS = ("pyproject", "plugin", "verify")


def _block(text: str, name: str) -> str:
    match = re.search(rf"<!-- guide-test:{name} -->\n```\w+\n(.*?)\n```", text, re.DOTALL)
    if match is None:
        pytest.fail(f"guide marker 'guide-test:{name}' missing or not followed by a code fence")
    return match.group(1) + "\n"


@pytest.fixture
def guide_env(tmp_path, monkeypatch):
    text = GUIDE.read_text(encoding="utf-8")
    blocks = {name: _block(text, name) for name in MARKERS}
    meta = tomllib.loads(blocks["pyproject"])
    project = meta["project"]
    (tmp_path / "pyproject.toml").write_text(blocks["pyproject"], encoding="utf-8")
    pkg = tmp_path / "my_first_plugin"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(blocks["plugin"], encoding="utf-8")
    # stand in for `uv pip install -e`: an installed-looking dist-info, no network, no pip
    dist = tmp_path / f"my_first_plugin-{project['version']}.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {project['name']}\nVersion: {project['version']}\n", encoding="utf-8"
    )
    eps = project["entry-points"]["rag_foundry.techniques"]
    lines = ["[rag_foundry.techniques]"] + [f"{k} = {v}" for k, v in eps.items()]
    (dist / "entry_points.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "my_first_plugin", raising=False)
    monkeypatch.chdir(ROOT)
    importlib.invalidate_caches()
    yield blocks
    sys.modules.pop("my_first_plugin", None)


def test_guide_has_all_markers():
    text = GUIDE.read_text(encoding="utf-8")
    for name in MARKERS:
        _block(text, name)


def test_missing_marker_fails():
    with pytest.raises(pytest.fail.Exception):
        _block("no markers here", "plugin")


def test_guide_verify_block_discovers_plugin(guide_env, capsys):
    exec(compile(guide_env["verify"], "<guide-verify>", "exec"), {"__name__": "guide_verify"})
    assert "['C11']" in capsys.readouterr().out


def test_guide_plugin_registered_and_runs(guide_env):
    registry = TechniqueRegistry(load_catalogue(CATALOGUE))
    report = discover_plugins(registry)
    assert [r.technique_id for r in report] == ["C11"]
    assert report[0].distribution == "my-first-plugin"
    cls = registry.plugin("C11")
    text = "page0\npage1\n"
    blocks = tuple(TextBlock(block_id=f"b{i}", start=i * 6, end=i * 6 + 5, kind="page", page_index=i) for i in range(2))
    assert len(check_chunker_run(cls, {"max_pages": 1}, ChunkInput(text=text, blocks=blocks))) == 2


def test_unknown_id_still_raises(guide_env):
    registry = TechniqueRegistry(load_catalogue(CATALOGUE))
    discover_plugins(registry)
    with pytest.raises(TechniqueError):
        registry.plugin("C999")
