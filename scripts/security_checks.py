#!/usr/bin/env python3
"""Secret scanning (tree and git history) and dependency audit.

Standard library only. External tools run as argument lists without a shell.
Output holds counts, file names, rule names and advisory ids only, never secret values.

    uv run python scripts/security_checks.py secrets
    uv run python scripts/security_checks.py history [--require]
    uv run python scripts/security_checks.py audit
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / ".secrets.baseline"
ALLOWLIST = ROOT / "config" / "security" / "audit_allowlist.json"
WEB_DIR = ROOT / "apps" / "web"
SKIP_NAMES = {"uv.lock", "package-lock.json", ".secrets.baseline"}
CHUNK_FILES = 100
CHUNK_CHARS = 20000  # stays below the Windows command line limit
BAD_NPM_SEVERITIES = {"high", "critical"}
ECOSYSTEMS = {"pypi", "npm"}

Pair = tuple[str, str]


# ---------------------------------------------------------------- secrets


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return b"\0" in fh.read(8192)
    except OSError:
        return True


def scannable_files(names: list[str], root: Path = ROOT) -> list[str]:
    """Repo-relative POSIX names, without lockfiles, binaries and missing files."""
    keep = []
    for name in names:
        if Path(name).name in SKIP_NAMES:
            continue
        path = root / name
        if not path.is_file() or is_binary(path):
            continue
        keep.append(name)
    return keep


def chunk(names: list[str], max_files: int = CHUNK_FILES, max_chars: int = CHUNK_CHARS) -> list[list[str]]:
    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for name in names:
        if current and (len(current) >= max_files or size + len(name) + 1 > max_chars):
            chunks.append(current)
            current, size = [], 0
        current.append(name)
        size += len(name) + 1
    if current:
        chunks.append(current)
    return chunks


def pairs_from_results(data: dict) -> set[Pair]:
    """(filename, hashed_secret) pairs; line numbers are ignored on purpose."""
    pairs: set[Pair] = set()
    for filename, items in data.get("results", {}).items():
        for item in items:
            pairs.add((filename.replace("\\", "/"), item["hashed_secret"]))
    return pairs


def rule_types(data: dict) -> dict[Pair, str]:
    return {
        (fn.replace("\\", "/"), item["hashed_secret"]): item.get("type", "?")
        for fn, items in data.get("results", {}).items()
        for item in items
    }


def run_detect_secrets(names: list[str]) -> dict:
    merged: dict = {"results": {}}
    for part in chunk(names):
        proc = subprocess.run(
            [sys.executable, "-m", "detect_secrets", "scan", *part],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            # Without UTF-8 mode, detect-secrets on Windows silently skips files it cannot decode.
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        if proc.returncode != 0:
            raise RuntimeError(f"detect-secrets exited {proc.returncode}")
        for filename, items in json.loads(proc.stdout).get("results", {}).items():
            merged["results"].setdefault(filename, []).extend(items)
    return merged


def cmd_secrets() -> int:
    if not BASELINE.is_file():
        print("secrets: .secrets.baseline is missing")
        return 1
    baseline = pairs_from_results(json.loads(BASELINE.read_text(encoding="utf-8")))
    names = scannable_files(tracked_files())
    found = run_detect_secrets(names)
    current = pairs_from_results(found)
    types = rule_types(found)
    new = sorted(current - baseline)
    print(f"secrets: scanned {len(names)} files, {len(current)} findings, {len(baseline)} baselined")
    for pair in new:
        print(f"  NEW {pair[0]} rule={types[pair]} value=<redacted>")
    print(f"secrets: {len(new)} new secrets")
    return 1 if new else 0


# ---------------------------------------------------------------- history


def cmd_history(require: bool = False) -> int:
    require = require or os.environ.get("RAGF_REQUIRE_GITLEAKS") == "1"
    exe = shutil.which("gitleaks")
    if exe is None:
        if require:
            print("gitleaks required but not installed")
            return 1
        print("gitleaks not installed; history scan skipped")
        return 0
    cmd = [exe, "git", "--redact", "--verbose", "--no-banner", "--exit-code", "1"]
    # --verbose names the place of each finding; --redact keeps the value out of the log.
    # .gitleaksignore at the repo root is picked up by default (-i defaults to ".").
    code = subprocess.run(cmd, cwd=ROOT, check=False).returncode
    print(f"history: gitleaks exit code {code}")
    return code


# ---------------------------------------------------------------- audit


def load_allowlist(path: Path = ALLOWLIST, today: dt.date | None = None) -> list[dict]:
    """Return unexpired entries. Raise ValueError on schema errors or expired entries."""
    today = today or dt.date.today()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("ignore"), list):
        raise ValueError("allowlist must be {'version': 1, 'ignore': [...]}")
    entries = []
    for entry in data["ignore"]:
        for key in ("id", "ecosystem", "package", "reason", "expires"):
            if not isinstance(entry.get(key), str) or not entry[key]:
                raise ValueError(f"allowlist entry missing '{key}'")
        if entry["ecosystem"] not in ECOSYSTEMS:
            raise ValueError(f"allowlist entry {entry['id']}: ecosystem must be pypi or npm")
        try:
            expires = dt.date.fromisoformat(entry["expires"])
        except ValueError as exc:
            raise ValueError(f"allowlist entry {entry['id']}: expires must be YYYY-MM-DD") from exc
        if expires < today:
            raise ValueError(f"allowlist entry {entry['id']} expired on {entry['expires']}")
        entries.append(entry)
    return entries


def allowed_ids(entries: list[dict], ecosystem: str) -> set[str]:
    return {e["id"] for e in entries if e["ecosystem"] == ecosystem}


def npm_findings(report: dict, allowed: set[str]) -> list[tuple[str, str, str]]:
    """(package, severity, id) for high/critical advisories not in the allowlist."""
    bad: set[tuple[str, str, str]] = set()
    for name, vuln in report.get("vulnerabilities", {}).items():
        for via in vuln.get("via", []):
            if not isinstance(via, dict):
                continue
            severity = via.get("severity", "")
            if severity not in BAD_NPM_SEVERITIES:
                continue
            url = str(via.get("url", ""))
            ghsa = url.rsplit("/", 1)[-1] if "GHSA-" in url else ""
            ids = {str(via.get("source", "")), ghsa} - {""}
            if ids & allowed:
                continue
            bad.add((str(via.get("name", name)), severity, ghsa or str(via.get("source", "?"))))
    return sorted(bad)


def audit_python(allowed: set[str]) -> int:
    uv = shutil.which("uv")
    if uv is None:
        print("audit python: uv not found")
        return 1
    with tempfile.TemporaryDirectory(prefix="ragf-audit-") as tmp:
        req = Path(tmp) / "requirements.txt"
        export = [uv, "export", "--locked", "--format", "requirements-txt", "--no-emit-workspace", "--all-packages"]
        proc = subprocess.run([*export, "-o", str(req)], cwd=ROOT, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            print(f"audit python: uv export failed (exit {proc.returncode})")
            return 1
        cmd = [sys.executable, "-m", "pip_audit", "-r", str(req), "--require-hashes", "--disable-pip", "-f", "json"]
        for vuln_id in sorted(allowed):
            cmd += ["--ignore-vuln", vuln_id]
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
    try:
        deps = json.loads(proc.stdout).get("dependencies", [])
    except json.JSONDecodeError:
        print(f"audit python: pip-audit failed (exit {proc.returncode}, no JSON output)")
        return 1
    vulns = [(d["name"], d.get("version", "?"), v["id"]) for d in deps for v in d.get("vulns", [])]
    print(f"audit python: {len(deps)} packages, {len(vulns)} vulnerabilities")
    for name, version, vuln_id in vulns:
        print(f"  VULN {name}=={version} {vuln_id}")
    return 1 if vulns or proc.returncode not in (0, 1) else 0


def audit_npm(allowed: set[str]) -> int:
    npm = shutil.which("npm")
    if npm is None or not (WEB_DIR / "package-lock.json").is_file():
        print("audit npm: npm or apps/web lockfile not found; skipped")
        return 0
    # --omit=dev: dev tools (vite, vitest, eslint) are not shipped in the built bundle.
    cmd = [npm, "audit", "--json", "--omit=dev"]
    proc = subprocess.run(cmd, cwd=WEB_DIR, capture_output=True, text=True, check=False)
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print(f"audit npm: npm audit failed (exit {proc.returncode}, no JSON output)")
        return 1
    if "error" in report and "vulnerabilities" not in report:
        print("audit npm: npm audit returned an error (registry unreachable?)")
        return 1
    bad = npm_findings(report, allowed)
    total = len(report.get("vulnerabilities", {}))
    print(f"audit npm: {total} vulnerable packages, {len(bad)} high/critical not allowlisted")
    for name, severity, adv in bad:
        print(f"  VULN {name} {severity} {adv}")
    return 1 if bad else 0


def cmd_audit() -> int:
    try:
        entries = load_allowlist()
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"audit: bad allowlist: {exc}")
        return 1
    py = audit_python(allowed_ids(entries, "pypi"))
    npm = audit_npm(allowed_ids(entries, "npm"))
    return 1 if (py or npm) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Secret scans and dependency audit.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("secrets", help="detect-secrets over tracked files vs .secrets.baseline")
    hist = sub.add_parser("history", help="gitleaks over git history")
    hist.add_argument("--require", action="store_true", help="fail when gitleaks is not installed")
    sub.add_parser("audit", help="pip-audit and npm audit")
    args = parser.parse_args(argv)
    if args.command == "secrets":
        return cmd_secrets()
    if args.command == "history":
        return cmd_history(args.require)
    return cmd_audit()


if __name__ == "__main__":
    raise SystemExit(main())
