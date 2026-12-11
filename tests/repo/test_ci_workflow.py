"""Static text checks on .github/workflows/ci.yml (stdlib only, no YAML dependency)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
TEXT = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
RELEASE = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
# owner/repo or owner/repo/path (e.g. github/codeql-action/init), always a full SHA plus a version comment
USES = re.compile(r"^\s*(-\s+)?uses:\s+[\w.-]+/[\w.-]+(?:/[\w.-]+)*@[0-9a-f]{40}\s+#\s+v\d+\.\d+\.\d+\s*$")


def test_every_action_in_every_workflow_is_pinned_to_a_sha_with_version_comment():
    files = sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))
    assert {f.name for f in files} >= {"ci.yml", "release.yml"}
    for path in files:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if re.match(r"^\s*(-\s+)?uses:", line)]
        assert lines, path.name
        for line in lines:
            assert USES.match(line), f"{path.name}: {line}"


def test_least_privilege():
    assert re.search(r"^permissions:\s*\n\s+contents: read\s*$", TEXT, re.MULTILINE)
    for banned in (": write", "secrets.", "pull_request_target"):
        assert banned not in TEXT, banned


def test_expected_commands_and_runners():
    for needle in (
        "uv sync --locked",
        "scripts/tasks.py check",
        "ubuntu-latest",
        "windows-latest",
        "npm ci",
        "npm run check:api",
        "working-directory: apps/web",
        "quickstart-smoke",
        "--compose-file compose.smoke.yaml",
    ):
        assert needle in TEXT, needle


def test_concurrency_cancels_superseded_runs():
    assert "cancel-in-progress: true" in TEXT


def test_release_workflow_is_read_only_by_default_and_not_pull_request_target():
    assert re.search(r"^permissions:\s*\n\s+contents: read\s*$", RELEASE, re.MULTILINE)
    assert "pull_request_target" not in RELEASE
    assert "pull_request:" not in RELEASE
    # Write scopes only on the publish job, which runs on tag pushes only.
    top, _, publish = RELEASE.partition("\n  publish:")
    assert publish
    assert "packages: write" not in top
    assert "id-token: write" not in top
    assert "github.event_name == 'push'" in publish
    assert "secrets.GITHUB_TOKEN" in RELEASE
    assert re.findall(r"secrets\.(\w+)", RELEASE) == ["GITHUB_TOKEN"]


def test_release_workflow_triggers_and_build_flags():
    assert 'tags: ["v*"]' in RELEASE
    assert "workflow_dispatch:" in RELEASE
    for needle in (
        "scripts/release.py check-tag",
        "--no-cache",
        "rewrite-timestamp=true",
        "type=sbom,generator=",
        "--provenance=mode=max",
        "oci-mediatypes=true",
        "push-by-digest=true",
        "not bit-identical",
    ):
        assert needle in RELEASE, needle
    assert re.search(r"SBOM_SCANNER_IMAGE: \S+:\S+@sha256:[0-9a-f]{64}", RELEASE)
    # The release tag is applied only after the pushed digest matches the verified one.
    assert RELEASE.index("differs from the verified reproducible digest") < RELEASE.index("imagetools create --tag")
    assert ":${TAG},push=true" not in RELEASE
