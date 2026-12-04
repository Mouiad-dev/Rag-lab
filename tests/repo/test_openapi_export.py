import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("openapi_export", ROOT / "scripts" / "export_openapi.py")
assert SPEC is not None and SPEC.loader is not None
export_openapi = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(export_openapi)


def test_check_passes_for_committed_file() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "export_openapi.py"), "--check"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_render_is_deterministic() -> None:
    assert export_openapi.render() == export_openapi.render()


def test_document_has_health_and_scout_paths() -> None:
    document = json.loads(export_openapi.render())
    paths = document["paths"]
    assert "/health" in paths
    assert any("/scout/" in path for path in paths)


def test_rendered_document_is_ascii() -> None:
    export_openapi.render().encode("ascii")


def test_check_rejects_stale_file(tmp_path: Path) -> None:
    stale_file = tmp_path / "openapi.json"
    stale_file.write_text("{}\n", encoding="utf-8")
    assert export_openapi.check(stale_file) != 0


def test_rag_foundry_environment_does_not_change_output(monkeypatch) -> None:
    expected = export_openapi.render()
    monkeypatch.setenv("RAG_FOUNDRY_RUNTIME_CONFIG_PATH", os.fspath(ROOT / "missing-config.json"))
    assert export_openapi.render() == expected
