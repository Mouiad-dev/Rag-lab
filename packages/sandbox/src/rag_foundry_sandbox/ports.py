"""Sandbox port: scoped ephemeral workspace, staged inputs, declared outputs, always destroyed."""

import secrets
from typing import Annotated, Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator
from rag_foundry_domain.documents import Scope, Sha256Hex

_FROZEN = ConfigDict(frozen=True, extra="forbid")
_MIB = 1024 * 1024


class SandboxSpec(BaseModel):
    """Resource and policy limits for one run. Network is denied in v1."""

    model_config = _FROZEN
    wall_s: Annotated[int, Field(ge=1, le=600)] = 30
    memory_mb: Annotated[int, Field(ge=64, le=4096)] = 512
    pids: Annotated[int, Field(ge=16, le=512)] = 64
    disk_mb: Annotated[int, Field(ge=1, le=1024)] = 64
    max_stage_bytes: Annotated[int, Field(ge=1)] = 8 * _MIB
    max_stage_total_bytes: Annotated[int, Field(ge=1)] = 32 * _MIB
    max_output_bytes: Annotated[int, Field(ge=1)] = 8 * _MIB
    max_stdio_bytes: Annotated[int, Field(ge=1)] = 64 * 1024
    network: Literal["none"] = "none"
    declared_outputs: Annotated[tuple[str, ...], Field(max_length=16)] = ()

    @field_validator("declared_outputs")
    @classmethod
    def _no_duplicates(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("declared_outputs must be unique")
        return value


def _new_sandbox_id() -> str:
    return secrets.token_hex(16)


class SandboxHandle(BaseModel):
    model_config = _FROZEN
    sandbox_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")] = Field(default_factory=_new_sandbox_id)
    run_id: Annotated[str, Field(min_length=1, max_length=128)]
    scope: Scope
    backend_id: Annotated[str, Field(min_length=1, max_length=64)]


class StagedInput(BaseModel):
    model_config = _FROZEN
    name: str
    size: int
    sha256: Sha256Hex


class CollectedOutput(BaseModel):
    model_config = _FROZEN
    name: str
    size: int
    sha256: Sha256Hex
    data: bytes


class DestroyReport(BaseModel):
    model_config = _FROZEN
    removed: bool
    dropped_undeclared: int = 0


@runtime_checkable
class Sandbox(Protocol):
    backend_id: str
    isolation: Literal["none", "container", "microvm"]

    async def create(self, run_id: str, scope: Scope, spec: SandboxSpec) -> SandboxHandle: ...

    async def stage(self, handle: SandboxHandle, name: str, data: bytes) -> StagedInput: ...

    async def execute(self, handle: SandboxHandle, request: Any) -> Any: ...

    async def collect(self, handle: SandboxHandle) -> list[CollectedOutput]: ...

    async def destroy(self, handle: SandboxHandle) -> DestroyReport: ...
