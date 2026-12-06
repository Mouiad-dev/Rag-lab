#!/usr/bin/env python3
"""Dependency license report: Python distributions and npm lockfile packages.

Standard library only. Prints a table and flags GPL, AGPL, LGPL, unknown or missing
licenses for owner review. It is a report, not a gate: the exit code is always 0.
"""

from __future__ import annotations

import json
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NPM_LOCK = ROOT / "apps" / "web" / "package-lock.json"

COPYLEFT = re.compile(r"\b(A?GPL|LGPL)\b|GNU (Affero |Lesser |Library )?General Public", re.IGNORECASE)
UNKNOWN_VALUES = {"", "unknown", "none", "n/a", "see license file", "see license in license"}


def classify(licenses: list[str]) -> str:
    """Return 'ok', 'copyleft' or 'unknown' for a list of declared license strings."""
    cleaned = [x.strip() for x in licenses if x and x.strip()]
    if any(COPYLEFT.search(x) for x in cleaned):
        return "copyleft"
    if not cleaned or all(x.lower() in UNKNOWN_VALUES for x in cleaned):
        return "unknown"
    return "ok"


def python_licenses(dist: metadata.Distribution) -> list[str]:
    meta = dist.metadata
    found: list[str] = []
    expression = meta.get("License-Expression")
    if expression:
        found.append(expression)
    legacy = meta.get("License")
    if legacy and len(legacy) <= 120 and "\n" not in legacy.strip():
        found.append(legacy)
    found.extend(c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::"))
    return found


def python_rows() -> list[tuple[str, str, str, str, str]]:
    rows = {}
    for dist in metadata.distributions():
        name = dist.metadata.get("Name")
        if not name:
            continue
        licenses = python_licenses(dist)
        rows[name.lower()] = ("python", name, dist.version, "; ".join(licenses) or "-", classify(licenses))
    return [row for _, row in sorted(rows.items())]


def npm_rows(lock: Path = NPM_LOCK) -> list[tuple[str, str, str, str, str]]:
    if not lock.is_file():
        return []
    data = json.loads(lock.read_text(encoding="utf-8"))
    rows = []
    for path, entry in sorted(data.get("packages", {}).items()):
        if not path:
            continue
        name = path.rsplit("node_modules/", 1)[-1]
        declared = entry.get("license")
        if isinstance(declared, str):
            licenses = [declared]
        else:
            licenses = [x.get("type", "") for x in declared or [] if isinstance(x, dict)]
        rows.append(("npm", name, entry.get("version", "-"), "; ".join(licenses) or "-", classify(licenses)))
    return rows


def main() -> int:
    rows = python_rows() + npm_rows()
    print(f"{'eco':<7}{'package':<40}{'version':<14}{'license':<42}status")
    flagged = []
    for eco, name, version, lic, status in rows:
        mark = "" if status == "ok" else f"REVIEW ({status})"
        print(f"{eco:<7}{name[:39]:<40}{version[:13]:<14}{lic[:41]:<42}{mark}")
        if status != "ok":
            flagged.append((eco, name, version, lic, status))
    print(f"\n{len(rows)} packages, {len(flagged)} flagged for owner review (copyleft or unknown license).")
    for eco, name, version, lic, status in flagged:
        print(f"  flagged: {eco} {name} {version} [{lic}] {status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
