import hashlib
from pathlib import Path

from rag_foundry_worker.scout_cli import main


def test_fixture_dry_run_is_offline_cited_and_read_only(monkeypatch, tmp_path, capsys):
    repo = Path(__file__).resolve().parents[2]
    catalogue = repo / "config" / "techniques.json"
    before = hashlib.sha256(catalogue.read_bytes()).hexdigest()
    monkeypatch.chdir(tmp_path)
    original_cwd = Path.cwd()

    exit_code = main(
        [
            "run",
            "--dry-run",
            "--fixtures",
            str(repo / "tests" / "scout" / "fixtures" / "dry_run"),
            "--store",
            "memory",
            "--model",
            "fake",
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "stop_reason: completed" in output
    assert "https://example.org/scout/alpha" in output
    assert "retrieved 2026-11-03" in output
    assert "https://arxiv.org/abs/2409.04701" in output
    assert '"duplicates": 3' in output
    assert r"\*\*Hostile\*\* \<script\>" in output
    assert "<script>" not in output
    assert "onerror=alert" not in output
    assert Path.cwd() == original_cwd
    assert hashlib.sha256(catalogue.read_bytes()).hexdigest() == before


def test_missing_catalogue_and_store_errors_print_only_codes(monkeypatch, tmp_path, capsys):
    from rag_foundry_scout.ports import ScoutStoreError
    from rag_foundry_worker import scout_cli

    monkeypatch.chdir(tmp_path)
    assert main(["run", "--dry-run", "--catalogue", str(tmp_path / "missing.json")]) == 2
    assert capsys.readouterr().out.strip() == "scout_config_invalid"

    async def boom(*_args):
        raise ScoutStoreError("x")

    monkeypatch.setattr(scout_cli, "_run", boom)
    assert main(["run", "--dry-run"]) == 2
    captured = capsys.readouterr()
    assert captured.out.strip() == "scout_store_error"
    assert captured.err == ""


def test_invalid_config_prints_only_stable_error_code(monkeypatch, tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{invalid", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(["run", "--dry-run", "--config", str(bad), "--store", "memory"]) == 2
    captured = capsys.readouterr()
    assert captured.out.strip() == "scout_config_invalid"
    assert captured.err == ""
