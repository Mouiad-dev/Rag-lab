import asyncio
import secrets

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import (
    CredentialBroker,
    ExecRequest,
    FakeExit,
    FakeSandbox,
    SandboxError,
    SandboxSpec,
    collect_checked,
    sandbox_run,
)

SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
NAME = "RAG_TEST_CANARY_SECRET"


@pytest.fixture
def canary(monkeypatch):
    value = secrets.token_hex(16)
    monkeypatch.setenv(NAME, value)
    return value


def make(tmp_path, handler):
    return FakeSandbox(tmp_path / "root", handler, CredentialBroker(frozenset({NAME})))


def dirs(sb):
    return list(sb.root.iterdir()) if sb.root.exists() else []


REQ = ExecRequest(argv=("tool", "--flag"), env={"LANG": "C"})


def test_canary_stdout_redacted_and_never_surfaces(tmp_path, canary):
    async def handler(view, request):
        return FakeExit(0, f"out {canary}".encode(), f"err {canary}".encode())

    sb = make(tmp_path, handler)

    async def main():
        async with sandbox_run(sb, "r", SCOPE, SandboxSpec()) as h:
            return await sb.execute(h, REQ)

    result = asyncio.run(main())
    assert result.secret_redacted is True
    assert canary.encode() not in result.stdout + result.stderr
    assert canary not in repr(result)
    assert canary not in repr(sb.received)
    assert sb.received[0].env_keys == ("LANG",)
    assert sb.received[0].argv == ("tool", "--flag")


def test_redacted_then_truncated(tmp_path, canary):
    async def handler(view, request):
        return FakeExit(3, b"x" * 100 + canary.encode(), b"")

    sb = make(tmp_path, handler)

    async def main():
        async with sandbox_run(sb, "r", SCOPE, SandboxSpec(max_stdio_bytes=100 + 5)) as h:
            return await sb.execute(h, REQ)

    result = asyncio.run(main())
    assert result.exit_code == 3
    assert result.secret_redacted is True
    assert result.stdout_truncated is True
    assert canary[:5].encode() not in result.stdout  # a split secret prefix must not survive
    assert len(result.stdout) == 105


def test_stdin_cap(tmp_path, canary):
    async def handler(view, request):
        return FakeExit()

    sb = make(tmp_path, handler)

    async def main():
        async with sandbox_run(sb, "r", SCOPE, SandboxSpec(max_stdio_bytes=4)) as h:
            await sb.execute(h, ExecRequest(argv=("x",), stdin=b"12345"))

    with pytest.raises(SandboxError) as ei:
        asyncio.run(main())
    assert ei.value.code == "size_limit"


def test_ambient_env_not_in_view(tmp_path, canary, monkeypatch):
    monkeypatch.setenv("AMBIENT_FOO", "ambient-value")
    seen = {}

    async def handler(view, request):
        seen.update(view.env)
        return FakeExit()

    sb = make(tmp_path, handler)

    async def main():
        async with sandbox_run(sb, "r", SCOPE, SandboxSpec()) as h:
            await sb.execute(h, REQ)

    asyncio.run(main())
    assert seen == {"LANG": "C"}


def test_cross_run_isolation(tmp_path, canary):
    seen = {}

    async def handler(view, request):
        seen["inputs"] = view.list_inputs()
        try:
            view.read_input(f"../{seen['a_id']}/in/x")
        except SandboxError as exc:
            seen["code"] = exc.code
        return FakeExit()

    sb = make(tmp_path, handler)

    async def main():
        async with sandbox_run(sb, "a", SCOPE, SandboxSpec()) as a:
            seen["a_id"] = a.sandbox_id
            await sb.stage(a, "x", b"secret-a")
            async with sandbox_run(sb, "b", SCOPE, SandboxSpec()) as b:
                await sb.execute(b, REQ)

    asyncio.run(main())
    assert seen["inputs"] == []
    assert seen["code"] in {"invalid_name", "path_escape"}


def test_handler_reads_staged_and_writes_declared_output(tmp_path, canary):
    async def handler(view, request):
        view.write_output("o.txt", view.read_input("i.txt").upper())
        try:
            view.write_output("other.txt", b"x")
        except SandboxError as exc:
            assert exc.code == "undeclared_output"
        return FakeExit()

    sb = make(tmp_path, handler)

    async def main():
        async with sandbox_run(sb, "r", SCOPE, SandboxSpec(declared_outputs=("o.txt",))) as h:
            await sb.stage(h, "i.txt", b"abc")
            await sb.execute(h, REQ)
            return await sb.collect(h)

    outs = asyncio.run(main())
    assert [(o.name, o.data) for o in outs] == [("o.txt", b"ABC")]


def test_timeout_kills_and_destroys(tmp_path, canary):
    async def handler(view, request):
        await asyncio.sleep(30)
        return FakeExit()

    sb = make(tmp_path, handler)

    async def main():
        async with sandbox_run(sb, "r", SCOPE, SandboxSpec(wall_s=1)) as h:
            return await sb.execute(h, REQ)

    result = asyncio.run(main())
    assert result.killed == "timeout"
    assert result.exit_code is None
    assert dirs(sb) == []


def test_cancel_mid_execute_destroys(tmp_path, canary):
    async def handler(view, request):
        await asyncio.sleep(30)
        return FakeExit()

    sb = make(tmp_path, handler)

    async def main():
        flag = asyncio.Event()

        async def body():
            async with sandbox_run(sb, "r", SCOPE, SandboxSpec()) as h:
                flag.set()
                await sb.execute(h, REQ)

        task = asyncio.ensure_future(body())
        await flag.wait()
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert dirs(sb) == []


def test_canary_in_declared_output_refused_without_leak(tmp_path, canary):
    async def handler(view, request):
        view.write_output("o.txt", f"data {canary}".encode())
        return FakeExit()

    sb = make(tmp_path, handler)

    async def main():
        async with sandbox_run(sb, "r", SCOPE, SandboxSpec(declared_outputs=("o.txt",))) as h:
            await sb.execute(h, REQ)
            await sb.collect(h)

    with pytest.raises(SandboxError) as ei:
        asyncio.run(main())
    assert ei.value.code == "secret_in_output"
    assert canary not in str(ei.value) + repr(ei.value)
    assert dirs(sb) == []


def test_destroy_report_has_no_canary(tmp_path, canary):
    async def handler(view, request):
        return FakeExit()

    sb = make(tmp_path, handler)

    async def main():
        h = await sb.create("r", SCOPE, SandboxSpec())
        return await sb.destroy(h)

    report = asyncio.run(main())
    assert canary not in repr(report)
    assert report.removed is True


def test_fake_states_no_isolation(tmp_path, canary):
    async def handler(view, request):
        return FakeExit()

    sb = make(tmp_path, handler)
    assert sb.isolation == "none"
    assert sb.backend_id == "fake"
    assert FakeSandbox.__module__ and "does not isolate" in __import__(FakeSandbox.__module__, fromlist=["x"]).__doc__


def test_collect_checked_covers_any_backend(tmp_path, canary):
    """The shared helper checks outputs from any Sandbox, not just the fake."""
    from rag_foundry_sandbox import RunWorkspace

    ws = RunWorkspace(tmp_path / "root")
    broker = CredentialBroker(frozenset({NAME}))

    async def main():
        h = await ws.create("r", SCOPE, SandboxSpec(declared_outputs=("o.txt",)))
        (ws.root / h.sandbox_id / "out" / "o.txt").write_bytes(canary.encode())
        try:
            await collect_checked(ws, h, broker)
        finally:
            await ws.destroy(h)

    with pytest.raises(SandboxError) as ei:
        asyncio.run(main())
    assert ei.value.code == "secret_in_output"
