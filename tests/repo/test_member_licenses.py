import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = ["apps", "packages", "examples/plugins"]


def _member_pyprojects():
    for scan_dir in SCAN_DIRS:
        for pyproject in sorted((ROOT / scan_dir).rglob("pyproject.toml")):
            if "node_modules" in pyproject.parts or ".venv" in pyproject.parts:
                continue
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            project = data.get("project")
            if isinstance(project, dict) and "license-files" in project:
                yield pyproject, project["license-files"]


def test_members_declare_license_files():
    found = list(_member_pyprojects())
    assert len(found) == 20, [str(p.relative_to(ROOT)) for p, _ in found]


def test_every_listed_license_file_exists_and_matches_root():
    root_bytes = (ROOT / "LICENSE").read_bytes()
    problems = []
    for pyproject, license_files in _member_pyprojects():
        for name in license_files:
            target = pyproject.parent / name
            rel = target.relative_to(ROOT).as_posix()
            if not target.is_file():
                problems.append(f"missing: {rel}")
            elif target.read_bytes() != root_bytes:
                problems.append(f"differs from root LICENSE: {rel}")
    assert problems == [], "copy the root LICENSE byte for byte into each member: " + "; ".join(problems)
