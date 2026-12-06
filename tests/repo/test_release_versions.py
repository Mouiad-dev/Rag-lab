"""Release version checks: the repo is consistent, and drift or bad tags fail."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def release() -> ModuleType:
    spec = importlib.util.spec_from_file_location("release_script", ROOT / "scripts" / "release.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MEMBERS = ["packages/alpha", "apps/beta"]


def _make_repo(base: Path, version: str = "0.1.0", changelog_version: str | None = None) -> Path:
    """Build a minimal tree with the same version layout as the real repo."""
    base.mkdir(parents=True, exist_ok=True)
    (base / "pyproject.toml").write_text(
        "[tool.uv.workspace]\nmembers = [" + ", ".join(f'"{m}"' for m in MEMBERS) + "]\n",
        encoding="utf-8",
    )
    for member in MEMBERS:
        path = base / member
        path.mkdir(parents=True)
        (path / "pyproject.toml").write_text(
            f'[project]\nname = "pkg-{path.name}"\nversion = "{version}"\n',
            encoding="utf-8",
        )
    web = base / "apps" / "web"
    web.mkdir(parents=True, exist_ok=True)
    (web / "package.json").write_text(
        json.dumps({"name": "@ragf/web", "version": version, "private": True}, indent=2) + "\n",
        encoding="utf-8",
    )
    lock = {
        "name": "@ragf/web",
        "version": version,
        "lockfileVersion": 3,
        "requires": True,
        "packages": {"": {"name": "@ragf/web", "version": version}},
    }
    (web / "package-lock.json").write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    heading_version = changelog_version or version
    (base / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## [{heading_version}] - unreleased\n\n### Added\n\n- Test entry.\n",
        encoding="utf-8",
    )
    return base


def test_repo_versions_and_changelog_are_consistent(release: ModuleType) -> None:
    assert release.run(["check"], root=ROOT) == 0


def test_repo_version_is_0_1_0(release: ModuleType) -> None:
    assert release.repo_version(ROOT) == "0.1.0"


@pytest.mark.parametrize("tag", ["v0.1.0", "v0.1.0-rc.1", "v0.1.0-rc.12"])
def test_matching_tags_pass(release: ModuleType, tag: str) -> None:
    assert release.run(["check-tag", tag], root=ROOT) == 0


@pytest.mark.parametrize("tag", ["v0.2.0", "v0.1.0-rc.0", "v0.1.0-rc", "0.1.0", "v0.1.0-beta.1", "v0.1"])
def test_bad_tags_fail(release: ModuleType, tag: str) -> None:
    assert release.run(["check-tag", tag], root=ROOT) == 1


def test_fixture_repo_passes_check(release: ModuleType, tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "ok")
    assert release.run(["check"], root=repo) == 0


def test_member_version_drift_fails(release: ModuleType, tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "drift")
    drifted = repo / "apps" / "beta" / "pyproject.toml"
    drifted.write_text('[project]\nname = "pkg-beta"\nversion = "0.2.0"\n', encoding="utf-8")
    assert release.run(["check"], root=repo) == 1


def test_web_version_drift_fails(release: ModuleType, tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "web-drift")
    pkg = repo / "apps" / "web" / "package.json"
    data = json.loads(pkg.read_text(encoding="utf-8"))
    data["version"] = "0.0.0"
    pkg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    assert release.run(["check"], root=repo) == 1


def test_lock_version_drift_fails(release: ModuleType, tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "lock-drift")
    lock = repo / "apps" / "web" / "package-lock.json"
    data = json.loads(lock.read_text(encoding="utf-8"))
    data["packages"][""]["version"] = "0.0.0"
    lock.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    assert release.run(["check"], root=repo) == 1


def test_missing_changelog_heading_fails(release: ModuleType, tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "no-heading", changelog_version="0.0.9")
    assert release.run(["check"], root=repo) == 1


def test_bump_updates_only_version_lines(release: ModuleType, tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "bump")
    before = {
        path: path.read_text(encoding="utf-8")
        for path in [
            repo / "packages" / "alpha" / "pyproject.toml",
            repo / "apps" / "beta" / "pyproject.toml",
            repo / "apps" / "web" / "package.json",
            repo / "apps" / "web" / "package-lock.json",
        ]
    }
    assert release.run(["bump", "0.2.0"], root=repo) == 0
    assert release.repo_version(repo) == "0.2.0"
    for path, text in before.items():
        after = path.read_text(encoding="utf-8")
        assert after != text
        old_lines = text.splitlines()
        new_lines = after.splitlines()
        assert len(old_lines) == len(new_lines)
        for old, new in zip(old_lines, new_lines, strict=True):
            if old != new:
                assert "0.1.0" in old and "0.2.0" in new, (path, old, new)


def test_bump_rejects_bad_version(release: ModuleType, tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "bad-bump")
    assert release.run(["bump", "0.2"], root=repo) == 1
    assert release.run(["bump", "v0.2.0"], root=repo) == 1
    assert release.repo_version(repo) == "0.1.0"
