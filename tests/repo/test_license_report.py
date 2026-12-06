import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("license_report", ROOT / "scripts" / "license_report.py")
assert spec is not None and spec.loader is not None
license_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(license_report)


def test_permissive_licenses_are_ok():
    for value in ["MIT", "Apache-2.0", "BSD-3-Clause", "MIT OR Apache-2.0", "ISC", "MPL-2.0"]:
        assert license_report.classify([value]) == "ok", value


def test_copyleft_licenses_are_flagged():
    for value in ["GPL-3.0-only", "AGPL-3.0-or-later", "LGPL-2.1", "GNU Lesser General Public License v3 (LGPLv3)"]:
        assert license_report.classify([value]) == "copyleft", value
    assert license_report.classify(["MIT", "GPL-2.0"]) == "copyleft"


def test_missing_or_unknown_licenses_are_flagged():
    assert license_report.classify([]) == "unknown"
    assert license_report.classify(["", "  "]) == "unknown"
    assert license_report.classify(["UNKNOWN"]) == "unknown"


def test_npm_rows_read_license_field(tmp_path):
    lock = tmp_path / "package-lock.json"
    lock.write_text(
        json.dumps(
            {
                "packages": {
                    "": {"name": "root"},
                    "node_modules/a": {"version": "1.0.0", "license": "MIT"},
                    "node_modules/x/node_modules/b": {"version": "2.0.0", "license": "GPL-3.0"},
                    "node_modules/c": {"version": "3.0.0"},
                }
            }
        ),
        encoding="utf-8",
    )
    rows = {r[1]: r[4] for r in license_report.npm_rows(lock)}
    assert rows == {"a": "ok", "b": "copyleft", "c": "unknown"}


def test_report_always_exits_zero():
    assert license_report.main() == 0
