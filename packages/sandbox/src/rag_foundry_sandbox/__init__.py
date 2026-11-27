"""Sandbox port and per-run workspace (ADR-0025). File-level isolation only; no code execution here."""

from rag_foundry_sandbox.errors import CODES, SandboxError
from rag_foundry_sandbox.lifecycle import sandbox_run
from rag_foundry_sandbox.ports import (
    CollectedOutput,
    DestroyReport,
    Sandbox,
    SandboxHandle,
    SandboxSpec,
    StagedInput,
)
from rag_foundry_sandbox.workspace import RunWorkspace

__all__ = [
    "CODES",
    "CollectedOutput",
    "DestroyReport",
    "RunWorkspace",
    "Sandbox",
    "SandboxError",
    "SandboxHandle",
    "SandboxSpec",
    "StagedInput",
    "sandbox_run",
]
