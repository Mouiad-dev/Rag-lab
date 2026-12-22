"""Tests for scripts/security_checks.py. No network, no real scanners; subprocess is mocked."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.security

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "security_checks.py"
_spec = importlib.util.spec_from_file_location("security_checks_under_test", SCRIPT)
sc = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = sc
_spec.loader.exec_module(sc)

TODAY = dt.date(2026, 12, 6)


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "allow.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _entry(**over) -> dict:
    base = {"id": "GHSA-aaaa", "ecosystem": "npm", "package": "x", "reason": "r", "expires": "2027-01-01"}
    base.update(over)
    return base


def test_repo_allowlist_is_valid() -> None:
    assert isinstance(sc.load_allowlist(), list)


def test_allowlist_accepts_valid_entry(tmp_path: Path) -> None:
    path = _write(tmp_path, {"version": 1, "ignore": [_entry(), _entry(id="PYSEC-1", ecosystem="pypi")]})
    entries = sc.load_allowlist(path, today=TODAY)
    assert sc.allowed_ids(entries, "npm") == {"GHSA-aaaa"}
    assert sc.allowed_ids(entries, "pypi") == {"PYSEC-1"}


@pytest.mark.parametrize(
    "data",
    [
        {"version": 2, "ignore": []},
        {"version": 1},
        {"version": 1, "ignore": [_entry(ecosystem="cargo")]},
        {"version": 1, "ignore": [_entry(reason="")]},
        {"version": 1, "ignore": [{k: v for k, v in _entry().items() if k != "package"}]},
        {"version": 1, "ignore": [_entry(expires="01/01/2027")]},
    ],
)
def test_allowlist_schema_errors(tmp_path: Path, data: dict) -> None:
    with pytest.raises(ValueError):
        sc.load_allowlist(_write(tmp_path, data), today=TODAY)


def test_expired_allowlist_entry_fails(tmp_path: Path) -> None:
    path = _write(tmp_path, {"version": 1, "ignore": [_entry(expires="2026-12-05")]})
    with pytest.raises(ValueError, match="expired"):
        sc.load_allowlist(path, today=TODAY)
    # The expiry day itself is still valid.
    path = _write(tmp_path, {"version": 1, "ignore": [_entry(expires="2026-12-06")]})
    assert len(sc.load_allowlist(path, today=TODAY)) == 1


def test_baseline_comparison_ignores_line_numbers_and_path_style() -> None:
    fake = "".join(["fa", "ke", "-hash"])
    baseline = {"results": {"a/b.py": [{"hashed_secret": fake, "line_number": 3, "type": "T"}]}}
    moved = {"results": {"a\\b.py": [{"hashed_secret": fake, "line_number": 99, "type": "T"}]}}
    other = {"results": {"a/b.py": [{"hashed_secret": fake + "x", "line_number": 3, "type": "T"}]}}
    base_pairs = sc.pairs_from_results(baseline)
    assert sc.pairs_from_results(moved) - base_pairs == set()
    assert sc.pairs_from_results(other) - base_pairs == {("a/b.py", fake + "x")}


def test_chunking_respects_count_and_chars() -> None:
    names = [f"f{i}.py" for i in range(25)]
    parts = sc.chunk(names, max_files=10, max_chars=10_000)
    assert [len(p) for p in parts] == [10, 10, 5]
    assert [n for p in parts for n in p] == names
    small = sc.chunk(["aaaa", "bbbb", "cccc"], max_files=100, max_chars=10)
    assert small == [["aaaa", "bbbb"], ["cccc"]]
    assert sc.chunk([]) == []


def test_scannable_files_skips_lockfiles_binaries_and_missing(tmp_path: Path) -> None:
    (tmp_path / "ok.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "bin.dat").write_bytes(b"ab\0cd")
    (tmp_path / "uv.lock").write_text("x", encoding="utf-8")
    (tmp_path / ".secrets.baseline").write_text("{}", encoding="utf-8")
    names = ["ok.txt", "bin.dat", "uv.lock", ".secrets.baseline", "gone.txt"]
    assert sc.scannable_files(names, root=tmp_path) == ["ok.txt"]


def _completed(cmd, stdout="", returncode=0):
    return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")


def test_audit_python_passes_ignore_vuln_and_parses_vulns(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(sc.shutil, "which", lambda name: "/bin/uv")
    report = {"dependencies": [{"name": "pkg", "version": "1.0", "vulns": [{"id": "PYSEC-9"}]}, {"name": "ok"}]}

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == "export":
            return _completed(cmd)
        return _completed(cmd, json.dumps(report), 1)

    monkeypatch.setattr(sc.subprocess, "run", fake_run)
    assert sc.audit_python({"PYSEC-2", "PYSEC-1"}) == 1
    out = capsys.readouterr().out
    assert "2 packages, 1 vulnerabilities" in out and "pkg==1.0 PYSEC-9" in out
    export, audit = calls
    assert {"--locked", "--no-emit-workspace", "--all-packages"} <= set(export)
    assert "--require-hashes" in audit and "--disable-pip" in audit
    pairs = [(audit[i], audit[i + 1]) for i in range(len(audit) - 1) if audit[i] == "--ignore-vuln"]
    assert pairs == [("--ignore-vuln", "PYSEC-1"), ("--ignore-vuln", "PYSEC-2")]


def test_audit_python_clean_report_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sc.shutil, "which", lambda name: "/bin/uv")
    clean = json.dumps({"dependencies": [{"name": "ok", "version": "1", "vulns": []}]})
    monkeypatch.setattr(sc.subprocess, "run", lambda cmd, **kw: _completed(cmd, clean))
    assert sc.audit_python(set()) == 0


def test_detect_secrets_runs_in_utf8_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    # Without it, Windows skips files it cannot decode and reports nothing for them.
    seen: list[dict] = []

    def fake_run(cmd, **kwargs):
        seen.append(kwargs)
        return _completed(cmd, json.dumps({"results": {}}))

    monkeypatch.setattr(sc.subprocess, "run", fake_run)
    sc.run_detect_secrets(["a.md"])
    assert seen[0]["env"]["PYTHONUTF8"] == "1"


def test_cmd_secrets_end_to_end_with_mocked_subprocess(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys) -> None:
    known = "".join(["kno", "wn"])
    fresh = "".join(["fre", "sh"])
    baseline = tmp_path / ".secrets.baseline"
    baseline.write_text(
        json.dumps({"results": {"a.py": [{"hashed_secret": known, "line_number": 1, "type": "T"}]}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(sc, "BASELINE", baseline)
    monkeypatch.setattr(sc, "tracked_files", lambda: ["a.py", "uv.lock"])
    monkeypatch.setattr(sc, "scannable_files", lambda names: ["a.py"])
    scan = {"results": {"a.py": [{"hashed_secret": known, "line_number": 40, "type": "T"}]}}
    monkeypatch.setattr(sc.subprocess, "run", lambda cmd, **kw: _completed(cmd, json.dumps(scan)))
    assert sc.cmd_secrets() == 0
    assert "0 new secrets" in capsys.readouterr().out

    scan["results"]["a.py"].append({"hashed_secret": fresh, "line_number": 2, "type": "Rule X"})
    assert sc.cmd_secrets() == 1
    out = capsys.readouterr().out
    assert "1 new secrets" in out and "a.py rule=Rule X" in out and fresh not in out


def _no_gitleaks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sc.shutil, "which", lambda name: None)
    monkeypatch.delenv("RAGF_REQUIRE_GITLEAKS", raising=False)


def test_history_skips_when_gitleaks_missing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    _no_gitleaks(monkeypatch)
    assert sc.main(["history"]) == 0
    assert "gitleaks not installed; history scan skipped" in capsys.readouterr().out


def test_history_require_flag_fails_when_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    _no_gitleaks(monkeypatch)
    assert sc.main(["history", "--require"]) == 1
    assert "gitleaks required but not installed" in capsys.readouterr().out


def test_history_require_env_fails_when_missing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    _no_gitleaks(monkeypatch)
    monkeypatch.setenv("RAGF_REQUIRE_GITLEAKS", "1")
    assert sc.main(["history"]) == 1
    assert "gitleaks required but not installed" in capsys.readouterr().out


def test_history_runs_gitleaks_with_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(sc.shutil, "which", lambda name: "/bin/gitleaks")

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(sc.subprocess, "run", fake_run)
    assert sc.main(["history"]) == 1
    assert calls == [["/bin/gitleaks", "git", "--redact", "--verbose", "--no-banner", "--exit-code", "1"]]


def _npm_report() -> dict:
    return {
        "vulnerabilities": {
            "lib-a": {
                "via": [
                    {
                        "source": 111,
                        "name": "lib-a",
                        "severity": "high",
                        "url": "https://github.com/advisories/GHSA-high",
                    },
                    {
                        "source": 112,
                        "name": "lib-a",
                        "severity": "moderate",
                        "url": "https://github.com/advisories/GHSA-mod",
                    },
                ]
            },
            "lib-b": {"via": ["lib-a"]},
            "lib-c": {"via": [{"source": 113, "name": "lib-c", "severity": "critical", "url": "https://x/GHSA-crit"}]},
        }
    }


def test_npm_severity_filtering() -> None:
    found = sc.npm_findings(_npm_report(), set())
    assert found == [("lib-a", "high", "GHSA-high"), ("lib-c", "critical", "GHSA-crit")]


def test_npm_allowlisted_by_ghsa_or_source_id() -> None:
    assert sc.npm_findings(_npm_report(), {"GHSA-high"}) == [("lib-c", "critical", "GHSA-crit")]
    assert sc.npm_findings(_npm_report(), {"113", "GHSA-high"}) == []
    assert sc.npm_findings({"vulnerabilities": {}}, set()) == []
