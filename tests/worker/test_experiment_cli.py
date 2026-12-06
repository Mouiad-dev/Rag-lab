import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.experiment_testing import InMemoryExperimentRunRepository
from rag_foundry_domain.experiments import RESULTS_MAX_BYTES
from rag_foundry_worker.experiment_cli import main

from tests.evaluation.test_runner import execute


def _write(tmp_path):
    output = asyncio.run(execute())[0]
    path = tmp_path / "results.json"
    path.write_bytes(output.results_json.encode("utf-8"))
    return path, output


def test_record_created_then_existing(tmp_path, capsys):
    path, output = _write(tmp_path)
    repo = InMemoryExperimentRunRepository()
    assert main(["record", "--file", str(path), "--store", "memory"], memory_repo=repo) == 0
    first = capsys.readouterr().out
    assert first.splitlines()[-1] == "created"
    assert f"run_id: {output.run_id}" in first
    assert "recorded_by: local-cli" in first
    assert "results_sha256: " in first
    assert main(["record", "--file", str(path)], memory_repo=repo) == 0
    second = capsys.readouterr().out
    assert second.splitlines()[-1] == "existing"
    assert second.splitlines()[0] == first.splitlines()[0]
    assert len(asyncio.run(repo.list_runs(LOCAL_DEV_SCOPE))) == 1
    assert "dataset" not in first


def test_bad_inputs_exit_2(tmp_path, capsys):
    assert main(["record", "--file", str(tmp_path / "missing.json")]) == 2
    assert capsys.readouterr().out.strip() == "results_file_unreadable"
    big = tmp_path / "big.json"
    big.write_bytes(b"x" * (5 * 1024 * 1024))
    assert main(["record", "--file", str(big)]) == 2
    assert capsys.readouterr().out.strip() == "experiment_results_too_large"
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert main(["record", "--file", str(bad)]) == 2
    assert capsys.readouterr().out.strip() == "results_format_unsupported"
    binary = tmp_path / "bin.json"
    binary.write_bytes(b"\xff\xfe\x00")
    assert main(["record", "--file", str(binary)]) == 2
    assert capsys.readouterr().out.strip() == "results_file_unreadable"


def test_run_id_mismatch_exit_2(tmp_path, capsys):
    path, output = _write(tmp_path)
    payload = json.loads(output.results_json)
    payload["config"]["code_version"] = "tampered"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert main(["record", "--file", str(path)]) == 2
    assert capsys.readouterr().out.strip() == "results_run_id_mismatch"


def test_size_limit_does_not_trust_stat(tmp_path, monkeypatch, capsys):
    big = tmp_path / "big.json"
    big.write_bytes(b"x" * (RESULTS_MAX_BYTES + 1))
    real_stat = Path.stat

    class _Small:
        st_size = 10

    monkeypatch.setattr(Path, "stat", lambda self, *a, **k: _Small() if self == big else real_stat(self, *a, **k))
    assert main(["record", "--file", str(big)]) == 2
    assert capsys.readouterr().out.strip() == "experiment_results_too_large"


def test_sql_without_database_url_is_unavailable(tmp_path, monkeypatch, capsys):
    path, _ = _write(tmp_path)
    monkeypatch.setattr(
        "rag_foundry_worker.experiment_cli.load_settings", lambda *a, **k: SimpleNamespace(database_url=None)
    )
    assert main(["record", "--file", str(path), "--store", "sql"]) == 2
    assert capsys.readouterr().out.strip() == "experiment_store_unavailable"
