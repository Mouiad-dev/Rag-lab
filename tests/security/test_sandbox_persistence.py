"""Persistence guarantees: nothing a run writes survives into a later run or attempt (offline)."""

import asyncio
import re

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import CredentialBroker, ExecRequest, FakeExit, FakeSandbox, SandboxSpec, sandbox_run
from rag_foundry_sandbox.container import CliResult, ContainerSandbox

SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
IMAGE = "python:3.12-slim@sha256:" + "a" * 64
REQ = ExecRequest(argv=("python", "-c", "print(1)"), env={"LANG": "C"})
NAME_RE = re.compile(r"rf-sbx-([0-9a-f]{32})-(\d+)")


def _fake(tmp_path):
    async def handler(view, request):
        return FakeExit()

    return FakeSandbox(tmp_path / "root", handler, CredentialBroker(frozenset()))


def _listing(sb, handle):
    base = sb.root / handle.sandbox_id
    return sorted(p.name for p in (base / "in").iterdir()), sorted(p.name for p in (base / "out").iterdir())


def test_fake_second_run_sees_nothing_from_first(tmp_path):
    sb = _fake(tmp_path)
    spec = SandboxSpec(declared_outputs=("result.txt",))
    seen = {}

    async def main():
        async with sandbox_run(sb, "same-run", SCOPE, spec) as h1:
            await sb.stage(h1, "data.txt", b"run-1")
            out1 = sb.root / h1.sandbox_id / "out"
            (out1 / "result.txt").write_bytes(b"declared")
            (out1 / "undeclared.bin").write_bytes(b"undeclared")
            seen["id1"], seen["dir1"] = h1.sandbox_id, sb.root / h1.sandbox_id
        seen["dir1_after"] = seen["dir1"].exists()
        async with sandbox_run(sb, "same-run", SCOPE, spec) as h2:
            seen["id2"] = h2.sandbox_id
            seen["listing"] = _listing(sb, h2)
            seen["collected"] = await sb.collect(h2)

    asyncio.run(main())
    assert seen["dir1_after"] is False
    assert seen["id1"] != seen["id2"]
    assert seen["listing"] == ([], [])
    assert seen["collected"] == []


def test_fake_retried_attempt_after_exception_starts_clean(tmp_path):
    sb = _fake(tmp_path)
    spec = SandboxSpec(declared_outputs=("result.txt",))
    seen = {}

    async def main():
        with pytest.raises(RuntimeError):
            async with sandbox_run(sb, "retry-run", SCOPE, spec) as h1:
                await sb.stage(h1, "data.txt", b"attempt-1")
                out1 = sb.root / h1.sandbox_id / "out"
                (out1 / "result.txt").write_bytes(b"partial")
                (out1 / "undeclared.bin").write_bytes(b"junk")
                seen["id1"], seen["dir1"] = h1.sandbox_id, sb.root / h1.sandbox_id
                raise RuntimeError("attempt failed")
        seen["dir1_after"] = seen["dir1"].exists()
        async with sandbox_run(sb, "retry-run", SCOPE, spec) as h2:
            seen["id2"] = h2.sandbox_id
            seen["listing"] = _listing(sb, h2)

    asyncio.run(main())
    assert seen["dir1_after"] is False
    assert seen["id1"] != seen["id2"]
    assert seen["listing"] == ([], [])
    assert list(sb.root.iterdir()) == []


class _Runner:
    def __init__(self, start=None):
        self.calls: list[list[str]] = []
        self.start = start

    async def run(self, argv, *, stdin=None, timeout=None, max_bytes=1 << 20):
        argv = list(argv)
        self.calls.append(argv)
        sub = argv[1]
        if sub == "start":
            if self.start is not None:
                return await self.start(argv)
            return CliResult(0, b"ok\n")
        if sub == "inspect":
            return CliResult(0, b"false\n")
        return CliResult(0)

    def creates(self):
        return [c[2:] for c in self.calls if c[1] == "create"]

    def removals(self):
        return [c[-1] for c in self.calls if c[1:3] == ["rm", "-f"]]


def _sandbox(tmp_path, runner):
    return ContainerSandbox(IMAGE, root=tmp_path / "root", broker=CredentialBroker(frozenset()), runner=runner)


def _value(argv, flag):
    return argv[argv.index(flag) + 1]


def _check_create_argv(argv, handle, run_dir, n):
    name = _value(argv, "--name")
    assert name == f"rf-sbx-{handle.sandbox_id}-{n}"
    assert NAME_RE.fullmatch(name)
    assert "--tmpfs" in argv
    assert "-v" not in argv and "--volume" not in argv and "--volumes-from" not in argv
    assert "docker.sock" not in " ".join(argv)
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"]
    assert mounts
    for mount in mounts:
        parts = mount.split(",")
        assert "type=bind" in parts
        assert not any(p.startswith("type=volume") for p in parts)
        source = next(p for p in parts if p.startswith("source=")).removeprefix("source=")
        assert source.startswith(run_dir)
    return name


def test_container_create_mounts_are_run_dir_binds_and_removed_on_success(tmp_path):
    runner = _Runner()
    sb = _sandbox(tmp_path, runner)
    seen = {}

    async def go():
        async with sandbox_run(sb, "persist-1", SCOPE, SandboxSpec()) as h:
            seen["h"] = h
            seen["run_dir"] = str((sb.root / h.sandbox_id).resolve())
            await sb.execute(h, REQ)
            seen["removed"] = list(runner.removals())  # removed by execute itself, before destroy

    asyncio.run(go())
    name = _check_create_argv(runner.creates()[0], seen["h"], seen["run_dir"], 1)
    assert seen["removed"] == [name]
    order = [c[1] for c in runner.calls]
    assert order.index("create") < order.index("start") < order.index("rm")


def test_container_removed_after_timeout(tmp_path):
    async def start(argv):
        return CliResult(-1, b"partial", timed_out=True)

    runner = _Runner(start)
    sb = _sandbox(tmp_path, runner)
    seen = {}

    async def go():
        async with sandbox_run(sb, "persist-2", SCOPE, SandboxSpec()) as h:
            seen["h"], seen["run_dir"] = h, str((sb.root / h.sandbox_id).resolve())
            seen["res"] = await sb.execute(h, REQ)
            seen["removed"] = list(runner.removals())

    asyncio.run(go())
    assert seen["res"].killed == "timeout"
    name = _check_create_argv(runner.creates()[0], seen["h"], seen["run_dir"], 1)
    assert seen["removed"] == [name]


def test_container_removed_after_exception(tmp_path):
    async def start(argv):
        raise RuntimeError("boom")

    runner = _Runner(start)
    sb = _sandbox(tmp_path, runner)
    seen = {}

    async def go():
        async with sandbox_run(sb, "persist-3", SCOPE, SandboxSpec()) as h:
            seen["h"], seen["run_dir"] = h, str((sb.root / h.sandbox_id).resolve())
            try:
                await sb.execute(h, REQ)
            finally:
                seen["removed"] = list(runner.removals())

    with pytest.raises(RuntimeError):
        asyncio.run(go())
    name = _check_create_argv(runner.creates()[0], seen["h"], seen["run_dir"], 1)
    assert seen["removed"] == [name]
    assert list(sb.root.iterdir()) == []


def test_container_two_executes_use_distinct_n_and_two_removals(tmp_path):
    runner = _Runner()
    sb = _sandbox(tmp_path, runner)
    seen = {}

    async def go():
        async with sandbox_run(sb, "persist-4", SCOPE, SandboxSpec()) as h:
            seen["h"], seen["run_dir"] = h, str((sb.root / h.sandbox_id).resolve())
            await sb.execute(h, REQ)
            await sb.execute(h, REQ)
            seen["removed"] = list(runner.removals())

    asyncio.run(go())
    creates = runner.creates()
    assert len(creates) == 2
    names = [_check_create_argv(creates[i], seen["h"], seen["run_dir"], i + 1) for i in range(2)]
    assert names[0] != names[1]
    assert [NAME_RE.fullmatch(n).group(2) for n in names] == ["1", "2"]
    assert seen["removed"] == names
