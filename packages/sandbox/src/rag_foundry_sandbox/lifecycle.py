"""Destroy-always lifecycle: the sandbox is destroyed on success, error and cancellation."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from rag_foundry_domain.documents import Scope

from rag_foundry_sandbox.errors import SandboxError
from rag_foundry_sandbox.ports import Sandbox, SandboxHandle, SandboxSpec


@asynccontextmanager
async def sandbox_run(sandbox: Sandbox, run_id: str, scope: Scope, spec: SandboxSpec) -> AsyncIterator[SandboxHandle]:
    # create is not shielded: a cancel during create can leave an orphan; the P8.4 orphan sweep covers it.
    handle = await sandbox.create(run_id, scope, spec)
    try:
        yield handle
    except BaseException as body_exc:
        try:
            await _shielded_destroy(sandbox, handle)
        except SandboxError as destroy_exc:
            body_exc.add_note(destroy_exc.code)
        except Exception:
            body_exc.add_note("destroy_failed")
        raise
    else:
        await _shielded_destroy(sandbox, handle)


async def _shielded_destroy(sandbox: Sandbox, handle: SandboxHandle) -> None:
    task = asyncio.ensure_future(sandbox.destroy(handle))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        # Cancelled while destroying: let the destroy finish, then keep cancelling.
        await asyncio.wait({task})
        if not task.cancelled():
            task.exception()  # retrieve so a destroy failure is never an unretrieved task exception
        raise
