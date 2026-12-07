"""Release version helper (stdlib only).

Commands:
  check              all workspace and web versions are equal and CHANGELOG.md has
                     a "## [<version>]" heading
  check-tag <tag>    tag must be v<version> or v<version>-rc.<n> for the repo version
  bump <version>     set every workspace and web version to <version> (X.Y.Z)

`bump` does not refresh uv.lock; run `uv lock` afterwards.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
TAG = re.compile(r"^v(?P<version>\d+\.\d+\.\d+)(?:-rc\.(?P<rc>[1-9]\d*))?$")
PYPROJECT_VERSION_LINE = re.compile(r'^version = "[^"]*"(?=\r?$)', re.MULTILINE)


class ReleaseError(Exception):
    """A release check failed; the message is printed to stderr."""


def _read_text(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


def _write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def member_pyprojects(root: Path) -> list[Path]:
    """Return the workspace member pyproject files listed in the root pyproject."""
    data = tomllib.loads(_read_text(root / "pyproject.toml"))
    members = data["tool"]["uv"]["workspace"]["members"]
    paths = []
    for member in members:
        path = root / member / "pyproject.toml"
        if not path.is_file():
            raise ReleaseError(f"workspace member has no pyproject.toml: {member}")
        paths.append(path)
    return paths


def collect_versions(root: Path) -> dict[str, str]:
    """Map each versioned file (relative POSIX path, with a key) to its version string."""
    versions: dict[str, str] = {}
    for path in member_pyprojects(root):
        data = tomllib.loads(_read_text(path))
        versions[path.parent.relative_to(root).as_posix() + "/pyproject.toml"] = data["project"]["version"]
    web_pkg = root / "apps" / "web" / "package.json"
    web_lock = root / "apps" / "web" / "package-lock.json"
    versions["apps/web/package.json"] = json.loads(_read_text(web_pkg))["version"]
    lock = json.loads(_read_text(web_lock))
    versions["apps/web/package-lock.json (top level)"] = lock["version"]
    versions["apps/web/package-lock.json (packages[''])"] = lock["packages"][""]["version"]
    return versions


def repo_version(root: Path) -> str:
    """Return the single version shared by every versioned file, or raise."""
    versions = collect_versions(root)
    distinct = set(versions.values())
    if len(distinct) != 1:
        lines = "\n".join(f"  {name}: {value}" for name, value in sorted(versions.items()))
        raise ReleaseError(f"versions drift; expected one value:\n{lines}")
    version = distinct.pop()
    if not SEMVER.match(version):
        raise ReleaseError(f"version is not X.Y.Z: {version!r}")
    return version


def check(root: Path) -> str:
    version = repo_version(root)
    changelog = root / "CHANGELOG.md"
    if not changelog.is_file():
        raise ReleaseError("CHANGELOG.md is missing")
    heading = re.compile(r"^## \[" + re.escape(version) + r"\]", re.MULTILINE)
    if not heading.search(_read_text(changelog)):
        raise ReleaseError(f"CHANGELOG.md has no '## [{version}]' heading")
    return version


def check_tag(root: Path, tag: str) -> None:
    version = repo_version(root)
    match = TAG.match(tag)
    if not match:
        raise ReleaseError(f"tag {tag!r} is not v<version> or v<version>-rc.<n>")
    if match.group("version") != version:
        raise ReleaseError(f"tag {tag!r} does not match repo version {version}")


def bump(root: Path, new_version: str) -> list[str]:
    if not SEMVER.match(new_version):
        raise ReleaseError(f"version must be X.Y.Z, got {new_version!r}")
    repo_version(root)  # refuse to bump a tree that already drifts
    changed: list[str] = []
    for path in member_pyprojects(root):
        text = _read_text(path)
        updated, count = PYPROJECT_VERSION_LINE.subn(f'version = "{new_version}"', text, count=1)
        if count != 1:
            raise ReleaseError(f"no version line found in {path.relative_to(root).as_posix()}")
        _write_text(path, updated)
        changed.append(path.relative_to(root).as_posix())

    web_pkg = root / "apps" / "web" / "package.json"
    pkg_text = _read_text(web_pkg)
    pkg = json.loads(pkg_text)
    pkg["version"] = new_version
    _write_text(web_pkg, _dump_json(pkg, pkg_text))
    changed.append("apps/web/package.json")

    web_lock = root / "apps" / "web" / "package-lock.json"
    lock_text = _read_text(web_lock)
    lock = json.loads(lock_text)
    lock["version"] = new_version
    lock["packages"][""]["version"] = new_version
    _write_text(web_lock, _dump_json(lock, lock_text))
    changed.append("apps/web/package-lock.json")
    return changed


def _dump_json(data: dict, original: str) -> str:
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if "\r\n" in original:
        text = text.replace("\n", "\r\n")
    return text


def run(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(prog="release.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="versions equal and CHANGELOG heading present")
    tag_parser = sub.add_parser("check-tag", help="tag matches the repo version")
    tag_parser.add_argument("tag")
    bump_parser = sub.add_parser("bump", help="set all versions to X.Y.Z")
    bump_parser.add_argument("version")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            version = check(root)
            print(f"ok: all versions are {version}; CHANGELOG has [{version}]")
        elif args.command == "check-tag":
            check_tag(root, args.tag)
            print(f"ok: tag {args.tag} matches repo version")
        elif args.command == "bump":
            changed = bump(root, args.version)
            print(f"bumped to {args.version}:")
            for name in changed:
                print(f"  {name}")
            print("next: run `uv lock`, then add the CHANGELOG heading for the new version")
    except ReleaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
