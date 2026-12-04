import asyncio

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import RunWorkspace, SandboxError, SandboxSpec, sandbox_run

SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")


def dirs(ws):
    return [path for path in ws.root.iterdir() if not path.name.endswith(".owner")] if ws.root.exists() else []


def test_destroyed_after_success(tmp_path):
    ws = RunWorkspace(tmp_path / "root")

    async def main():
        async with sandbox_run(ws, "r", SCOPE, SandboxSpec()) as h:
            await ws.stage(h, "a.txt", b"x")
            assert len(dirs(ws)) == 1

    asyncio.run(main())
    assert dirs(ws) == []
    assert not list(ws.root.glob("*.owner"))


def test_destroyed_after_exception(tmp_path):
    ws = RunWorkspace(tmp_path / "root")

    async def main():
        async with sandbox_run(ws, "r", SCOPE, SandboxSpec()):
            raise ValueError("boom")

    with pytest.raises(ValueError):
        asyncio.run(main())
    assert dirs(ws) == []
    assert not list(ws.root.glob("*.owner"))


def test_destroyed_after_cancel(tmp_path):
    ws = RunWorkspace(tmp_path / "root")

    async def body(started):
        async with sandbox_run(ws, "r", SCOPE, SandboxSpec()):
            started.set()
            await asyncio.sleep(60)

    async def main():
        started = asyncio.Event()
        task = asyncio.create_task(body(started))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert dirs(ws) == []
    assert not list(ws.root.glob("*.owner"))


def test_destroy_failure_keeps_original_error_with_note(tmp_path, monkeypatch):
    ws = RunWorkspace(tmp_path / "root")

    async def failing(handle):
        raise SandboxError("destroy_failed")

    monkeypatch.setattr(ws, "destroy", failing)

    async def main():
        async with sandbox_run(ws, "r", SCOPE, SandboxSpec()):
            raise ValueError("boom")

    with pytest.raises(ValueError) as ei:
        asyncio.run(main())
    assert "destroy_failed" in ei.value.__notes__


def test_destroy_failure_on_success_path_raises(tmp_path, monkeypatch):
    ws = RunWorkspace(tmp_path / "root")

    async def failing(handle):
        raise SandboxError("destroy_failed")

    monkeypatch.setattr(ws, "destroy", failing)

    async def main():
        async with sandbox_run(ws, "r", SCOPE, SandboxSpec()):
            pass

    with pytest.raises(SandboxError):
        asyncio.run(main())


def test_cancel_during_destroy_still_removes(tmp_path, monkeypatch):
    ws = RunWorkspace(tmp_path / "root")
    real = ws.destroy
    in_destroy = asyncio.Event
    state = {}

    async def slow(handle):
        state["entered"].set()
        await asyncio.sleep(0.05)
        return await real(handle)

    monkeypatch.setattr(ws, "destroy", slow)

    async def body():
        async with sandbox_run(ws, "r", SCOPE, SandboxSpec()):
            await asyncio.sleep(60)

    async def main():
        state["entered"] = in_destroy()
        task = asyncio.create_task(body())
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.wait_for(state["entered"].wait(), 5)
        task.cancel()  # second cancel while destroy runs
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert dirs(ws) == []
