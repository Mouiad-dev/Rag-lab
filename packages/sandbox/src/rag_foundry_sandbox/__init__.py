"""Sandbox port and per-run workspace (ADR-0025). File-level isolation only; no real code isolation here."""

from rag_foundry_sandbox.broker import CredentialBroker
from rag_foundry_sandbox.container import ContainerSandbox
from rag_foundry_sandbox.errors import CODES, SandboxError
from rag_foundry_sandbox.fake import FakeExit, FakeSandbox, FakeView
from rag_foundry_sandbox.lifecycle import sandbox_run
from rag_foundry_sandbox.policy import check_exec_request, collect_checked, require_isolation
from rag_foundry_sandbox.ports import (
    CollectedOutput,
    DestroyReport,
    ExecRequest,
    ExecResult,
    Sandbox,
    SandboxHandle,
    SandboxReaper,
    SandboxSpec,
    StagedInput,
)
from rag_foundry_sandbox.workspace import RunWorkspace

__all__ = [
    "CODES",
    "CollectedOutput",
    "ContainerSandbox",
    "CredentialBroker",
    "DestroyReport",
    "ExecRequest",
    "ExecResult",
    "FakeExit",
    "FakeSandbox",
    "FakeView",
    "RunWorkspace",
    "Sandbox",
    "SandboxError",
    "SandboxHandle",
    "SandboxReaper",
    "SandboxSpec",
    "StagedInput",
    "check_exec_request",
    "collect_checked",
    "require_isolation",
    "sandbox_run",
]
