"""Test double: enforces the port policy at the API; it does not isolate code.

The handler runs in the host process with full host privileges. Never use it for untrusted code.
"""

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from rag_foundry_domain.documents import Scope

from rag_foundry_sandbox.broker import CredentialBroker
from rag_foundry_sandbox.errors import SandboxError
from rag_foundry_sandbox.policy import check_exec_request, collect_checked
from rag_foundry_sandbox.ports import (
    CollectedOutput,
    DestroyReport,
    ExecRequest,
    ExecResult,
    SandboxHandle,
    SandboxSpec,
    StagedInput,
)
from rag_foundry_sandbox.workspace import _O_BINARY, _O_NOFOLLOW, RunWorkspace, _Record


@dataclass(frozen=True)
class FakeExit:
    exit_code: int = 0
    stdout: bytes = b""
    stderr: bytes = b""


class FakeView:
    """The only surface a handler sees: staged inputs, declared outputs and the request env."""

    def __init__(self, workspace: RunWorkspace, rec: _Record, env: dict[str, str]) -> None:
        self._ws = workspace
        self._rec = rec
        self.env = dict(env)

    def list_inputs(self) -> list[str]:
        return sorted(self._rec.staged_names)

    def read_input(self, name: str) -> bytes:
        path = self._ws._join(self._rec, "in", name)
        if name not in self._rec.staged_names:
            raise SandboxError("invalid_name")
        return path.read_bytes()

    def write_output(self, name: str, data: bytes) -> None:
        path = self._ws._join(self._rec, "out", name)
        if name not in self._rec.spec.declared_outputs:
            raise SandboxError("undeclared_output")
        if len(data) > self._rec.spec.max_output_bytes:
            raise SandboxError("size_limit")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_NOFOLLOW | _O_BINARY, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)


Handler = Callable[[FakeView, ExecRequest], Awaitable[FakeExit]]


@dataclass(frozen=True)
class Received:
    argv: tuple[str, ...]
    env_keys: tuple[str, ...]


class FakeSandbox:
    backend_id = "fake"
    isolation: Literal["none", "container", "microvm"] = "none"

    def __init__(self, root: Path, handler: Handler, broker: CredentialBroker) -> None:
        self._ws = RunWorkspace(root)
        self._handler = handler
        self._broker = broker
        self.received: list[Received] = []

    @property
    def root(self) -> Path:
        return self._ws.root

    async def create(self, run_id: str, scope: Scope, spec: SandboxSpec) -> SandboxHandle:
        handle = await self._ws.create(run_id, scope, spec)
        return handle.model_copy(update={"backend_id": self.backend_id})

    async def stage(self, handle: SandboxHandle, name: str, data: bytes) -> StagedInput:
        return await self._ws.stage(handle, name, data)

    async def execute(self, handle: SandboxHandle, request: ExecRequest) -> ExecResult:
        rec = self._ws._record(handle)
        check_exec_request(request, self._broker)
        cap = rec.spec.max_stdio_bytes
        if len(request.stdin) > cap:
            raise SandboxError("size_limit")
        self.received.append(Received(request.argv, tuple(request.env)))
        view = FakeView(self._ws, rec, dict(request.env))
        start = time.monotonic()
        try:
            out = await asyncio.wait_for(self._handler(view, request), timeout=rec.spec.wall_s)
        except TimeoutError:
            return ExecResult(exit_code=None, killed="timeout", wall_s=time.monotonic() - start)
        wall = time.monotonic() - start
        # Redact the full capture first, then truncate: truncating first could split a secret.
        stdout, stderr = self._broker.redact(out.stdout), self._broker.redact(out.stderr)
        redacted = stdout != out.stdout or stderr != out.stderr
        return ExecResult(
            exit_code=out.exit_code,
            stdout=stdout[:cap],
            stderr=stderr[:cap],
            stdout_truncated=len(stdout) > cap,
            stderr_truncated=len(stderr) > cap,
            secret_redacted=redacted,
            wall_s=wall,
        )

    async def collect(self, handle: SandboxHandle) -> list[CollectedOutput]:
        return await collect_checked(self._ws, handle, self._broker)

    async def destroy(self, handle: SandboxHandle) -> DestroyReport:
        return await self._ws.destroy(handle)

    async def reap_run(self, run_id: str, scope: Scope) -> int:
        return await self._ws.reap_run(run_id, scope)


__all__ = ["FakeExit", "FakeSandbox", "FakeView", "Handler", "Received"]
