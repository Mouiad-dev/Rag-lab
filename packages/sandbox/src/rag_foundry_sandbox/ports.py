"""Sandbox port: scoped ephemeral workspace, staged inputs, declared outputs, always destroyed."""

import re
import secrets
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator
from rag_foundry_domain.documents import Scope, Sha256Hex

_FROZEN = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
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


_ENV_KEY_RE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


class ExecRequest(BaseModel):
    """What the run's code gets: argv (never a shell string), an explicit env and stdin."""

    model_config = _FROZEN
    argv: Annotated[
        tuple[Annotated[str, Field(min_length=1, max_length=4096)], ...], Field(min_length=1, max_length=64)
    ]
    env: Mapping[str, str] = Field(default_factory=dict)
    stdin: bytes = b""

    @field_validator("argv")
    @classmethod
    def _no_nul(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any("\x00" in item for item in value):
            raise ValueError("argv items must not contain NUL")
        return value

    @field_validator("env")
    @classmethod
    def _env_shape(cls, value: Mapping[str, str]) -> Mapping[str, str]:
        if len(value) > 32:
            raise ValueError("at most 32 env entries")
        for key, val in value.items():
            if _ENV_KEY_RE.fullmatch(key) is None:
                raise ValueError("invalid env key")
            if len(val) > 1024 or "\x00" in val:
                raise ValueError("invalid env value")
        return MappingProxyType(dict(value))


class ExecResult(BaseModel):
    model_config = _FROZEN
    exit_code: int | None
    killed: Literal["none", "timeout", "memory", "pids", "output_cap", "cancelled"] = "none"
    stdout: bytes = b""
    stderr: bytes = b""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    secret_redacted: bool = False
    wall_s: float = 0.0


@runtime_checkable
class Sandbox(Protocol):
    backend_id: str
    isolation: Literal["none", "container", "microvm"]

    async def create(self, run_id: str, scope: Scope, spec: SandboxSpec) -> SandboxHandle: ...

    async def stage(self, handle: SandboxHandle, name: str, data: bytes) -> StagedInput: ...

    async def execute(self, handle: SandboxHandle, request: Any) -> Any: ...

    async def collect(self, handle: SandboxHandle) -> list[CollectedOutput]: ...

    async def destroy(self, handle: SandboxHandle) -> DestroyReport: ...


@runtime_checkable
class SandboxReaper(Protocol):
    async def reap_run(self, run_id: str, scope: Scope) -> int: ...
