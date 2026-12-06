"""Release gate: published v1 contract schemas must not change silently."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "packages" / "contracts" / "schemas"
SNAPSHOT = Path(__file__).with_name("contract_snapshots.json")
OPENAPI = ROOT / "apps" / "api" / "openapi.json"
NAME_RE = re.compile(r"^(?P<stem>.+)\.v(?P<n>[1-9][0-9]*)\.json$")
CHANGED = "v1 schema changed: bump to v2, or confirm an additive optional change and update the snapshot"


def canonical_hash(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _schema_files() -> list[Path]:
    return sorted(SCHEMAS.glob("*.json"))


def _snapshot() -> dict[str, str]:
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_schema_files_are_versioned_and_ids_match() -> None:
    files = _schema_files()
    assert files, "no contract schemas found"
    for path in files:
        match = NAME_RE.match(path.name)
        assert match, f"{path.name} must end in .vN.json"
        schema_id = json.loads(path.read_text(encoding="utf-8")).get("$id")
        if schema_id is not None:
            id_match = re.search(r"\.v([0-9]+)(?:\.json)?$", schema_id)
            assert id_match, f"{path.name}: $id has no version suffix"
            assert id_match.group(1) == match.group("n"), f"{path.name}: $id version differs"


def test_schema_hashes_match_snapshot() -> None:
    snapshot = _snapshot()
    for path in _schema_files():
        assert path.name in snapshot, f"{path.name} has no snapshot entry"
        assert canonical_hash(path) == snapshot[path.name], f"{path.name}: {CHANGED}"


def test_every_schema_has_a_snapshot_and_no_snapshot_is_orphaned() -> None:
    names = {p.name for p in _schema_files()}
    assert names == set(_snapshot()), "schema files and snapshot entries differ"


def test_any_schema_change_alters_the_canonical_hash(tmp_path: Path) -> None:
    source = _schema_files()[0]
    text = source.read_text(encoding="utf-8")
    edited = tmp_path / source.name
    edited.write_text(text.replace('"type"', '"typf"', 1), encoding="utf-8")
    assert canonical_hash(edited) != canonical_hash(source)


def test_openapi_paths_are_versioned_or_health() -> None:
    paths = json.loads(OPENAPI.read_text(encoding="utf-8"))["paths"]
    bad = [p for p in paths if not (p.startswith("/api/v1/") or p == "/health")]
    assert not bad, f"unversioned API paths: {bad}"
