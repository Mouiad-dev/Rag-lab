import asyncio
import hashlib
import shutil
import subprocess
import sys

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import SandboxError, SandboxSpec
from rag_foundry_sandbox.container import CliResult, ContainerSandbox
from rag_foundry_sandbox.workspace import RunWorkspace

SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
OTHER_SCOPE = Scope(tenant_id="8f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id=SCOPE.project_id)
WRONG_SCOPE = Scope(tenant_id="9f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id=SCOPE.project_id)


def run(coro):
    return asyncio.run(coro)


def test_reap_matches_run_and_scope_and_removes_orphan_marker(tmp_path):
    ws = RunWorkspace(tmp_path / "root")

    async def go():
        ours = await ws.create("attempt-1", SCOPE, SandboxSpec())
        other_run = await ws.create("attempt-2", SCOPE, SandboxSpec())
        other_scope = await ws.create("attempt-1", OTHER_SCOPE, SandboxSpec())
        orphan = await ws.create("attempt-1", SCOPE, SandboxSpec())
        shutil.rmtree(ws.root / orphan.sandbox_id)
        assert await ws.reap_run("attempt-1", WRONG_SCOPE) == 0
        assert (ws.root / other_run.sandbox_id).exists()
        assert (ws.root / other_scope.sandbox_id).exists()
        assert await ws.reap_run("attempt-1", SCOPE) == 2  # directory and orphan marker
        assert not (ws.root / ours.sandbox_id).exists()
        assert (ws.root / other_run.sandbox_id).exists()
        assert (ws.root / other_scope.sandbox_id).exists()

    run(go())


def test_reap_ignores_nonmatching_names_and_symlinked_directory(tmp_path):
    ws = RunWorkspace(tmp_path / "root")
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "keep.txt"
    victim.write_text("safe")
    (ws.root).mkdir()
    # An owner marker alone cannot authorize removal of a non-ID name.
    (ws.root / "not-an-id.owner").write_text('{"run_id":"r","scope_hash":"x"}')
    try:
        (ws.root / ("a" * 32)).symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    async def go():
        assert await ws.reap_run("r", SCOPE) == 0

    run(go())
    assert victim.read_text() == "safe"
    assert (ws.root / ("a" * 32)).is_symlink()
    assert (ws.root / "not-an-id.owner").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows junction behavior only")
def test_reap_rejects_junction_without_touching_target(tmp_path):
    ws = RunWorkspace(tmp_path / "root")
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "keep.txt"
    victim.write_text("safe")
    sandbox_id = "a" * 32
    ws.root.mkdir()
    scope_hash = hashlib.sha256(f"{SCOPE.tenant_id}:{SCOPE.project_id}".encode("ascii")).hexdigest()
    (ws.root / f"{sandbox_id}.owner").write_text(f'{{"run_id":"r","scope_hash":"{scope_hash}"}}')
    junction = ws.root / sandbox_id
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True)
    if result.returncode != 0:
        pytest.skip(f"junction creation failed: {result.stderr.decode(errors='replace')}")

    async def go():
        with pytest.raises(SandboxError) as raised:
            await ws.reap_run("r", SCOPE)
        assert raised.value.code == "reap_failed"

    run(go())
    assert victim.read_text() == "safe"
    assert junction.exists()


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.ps = [b"abcdef123456\n", b""]

    async def run(self, argv, **kwargs):
        argv = list(argv)
        self.calls.append(argv)
        if argv[1] == "ps":
            return CliResult(0, self.ps.pop(0))
        return CliResult(0)


def test_container_reap_filters_exact_run_label_and_verifies(tmp_path):
    import hashlib

    from rag_foundry_sandbox.broker import CredentialBroker

    runner = FakeRunner()
    image = "python:3.12-slim@sha256:" + "a" * 64
    sandbox = ContainerSandbox(image, root=tmp_path / "root", runner=runner, broker=CredentialBroker(frozenset()))
    run_id = "job-run:2"
    expected = "label=rag-foundry.run=" + hashlib.sha256(run_id.encode()).hexdigest()[:16]
    assert run(sandbox.reap_run(run_id, SCOPE)) == 1
    ps = [call for call in runner.calls if call[1] == "ps"]
    assert len(ps) == 2 and all(call[-1] == expected for call in ps)
    assert ["docker", "rm", "-f", "abcdef123456"] in runner.calls


def test_container_reap_fails_if_labelled_container_remains(tmp_path):
    from rag_foundry_sandbox.broker import CredentialBroker

    class Stubborn(FakeRunner):
        async def run(self, argv, **kwargs):
            argv = list(argv)
            self.calls.append(argv)
            if argv[1] == "ps":
                return CliResult(0, b"still-here\n")
            return CliResult(0)

    sandbox = ContainerSandbox(
        "python:3.12-slim@sha256:" + "a" * 64,
        root=tmp_path / "root",
        runner=Stubborn(),
        broker=CredentialBroker(frozenset()),
    )
    with pytest.raises(SandboxError) as raised:
        run(sandbox.reap_run("r", SCOPE))
    assert raised.value.code == "reap_failed"


def test_container_reap_of_stored_sandbox_id_skips_container_cli(tmp_path):
    from rag_foundry_sandbox.broker import CredentialBroker

    runner = FakeRunner()
    sandbox = ContainerSandbox(
        "python:3.12-slim@sha256:" + "a" * 64,
        root=tmp_path / "root",
        runner=runner,
        broker=CredentialBroker(frozenset()),
    )
    assert run(sandbox.reap_run("a" * 32, SCOPE)) == 0
    assert runner.calls == []
