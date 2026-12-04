"""Hardened Docker container backend, driven through the `docker` CLI with fixed argv (ADR-0025, D1).

No shell, no Python SDK. A development baseline, not a hostile multi-tenant boundary. Known gap: the bind-mounted
`out/` has no disk quota while the run is going (`--ulimit fsize` bounds each file; the total is checked at collect).
"""

import asyncio
import hashlib
import os
import re
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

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
from rag_foundry_sandbox.workspace import RunWorkspace

_IMAGE_RE = re.compile(r".+@sha256:[0-9a-f]{64}")
_USER_RE = re.compile(r"([0-9]+):([0-9]+)")
_UNSAFE_PATH_RE = re.compile(r"[,\"'\r\n\x00]")
_CLI_ENV_KEYS = (
    "PATH",
    "HOME",
    "USERPROFILE",
    "SYSTEMROOT",
    "APPDATA",
    "DOCKER_HOST",
    "DOCKER_CONFIG",
    "DOCKER_CONTEXT",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
)
_CAPTURE_MARGIN = 4096  # extra raw bytes kept so redaction sees a secret before truncation
_ADMIN_TIMEOUT_S = 30.0
_LABEL_SANDBOX = "rag-foundry.sandbox"
_LABEL_RUN = "rag-foundry.run"
_LABEL_ID = "rag-foundry.id"


@dataclass(frozen=True)
class CliResult:
    returncode: int
    stdout: bytes = b""
    stderr: bytes = b""
    timed_out: bool = False
    stdout_overflow: bool = False
    stderr_overflow: bool = False


class CliRunner(Protocol):
    async def run(
        self, argv: Sequence[str], *, stdin: bytes | None = None, timeout: float | None = None, max_bytes: int = 1 << 20
    ) -> CliResult: ...


@dataclass
class _Capture:
    limit: int
    buf: bytearray = field(default_factory=bytearray)
    overflow: bool = False


async def _drain(stream: asyncio.StreamReader | None, cap: _Capture) -> None:
    if stream is None:
        return
    while chunk := await stream.read(65536):
        room = cap.limit - len(cap.buf)
        if room > 0:
            cap.buf += chunk[:room]
        if len(chunk) > room:
            cap.overflow = True  # keep draining so the CLI never blocks, but keep nothing more


async def _feed(proc: asyncio.subprocess.Process, data: bytes) -> None:
    if proc.stdin is None:
        return
    try:
        proc.stdin.write(data)
        await proc.stdin.drain()
        proc.stdin.close()
    except (BrokenPipeError, ConnectionResetError):
        pass


def _cli_env() -> dict[str, str]:
    return {k: os.environ[k] for k in _CLI_ENV_KEYS if k in os.environ}


class SubprocessCliRunner:
    """Runs the CLI with `create_subprocess_exec` (never a shell) and a minimal environment."""

    async def run(
        self, argv: Sequence[str], *, stdin: bytes | None = None, timeout: float | None = None, max_bytes: int = 1 << 20
    ) -> CliResult:
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=_cli_env(),
            )
        except OSError:
            raise SandboxError("backend_unavailable") from None
        out, err = _Capture(max_bytes), _Capture(max_bytes)
        timed_out = False
        try:
            try:
                async with asyncio.timeout(timeout):
                    jobs = [_drain(proc.stdout, out), _drain(proc.stderr, err), proc.wait()]
                    if stdin is not None:
                        jobs.append(_feed(proc, stdin))
                    await asyncio.gather(*jobs)
            except TimeoutError:
                timed_out = True
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        return CliResult(
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=bytes(out.buf),
            stderr=bytes(err.buf),
            timed_out=timed_out,
            stdout_overflow=out.overflow,
            stderr_overflow=err.overflow,
        )


def default_user() -> str:
    """Native Linux Docker: the host uid:gid (so 0o700 run dirs work). Elsewhere, or as host root: 65534:65534."""
    if sys.platform == "linux" and hasattr(os, "getuid"):
        uid, gid = os.getuid(), os.getgid()
        if uid != 0 and gid != 0:
            return f"{uid}:{gid}"
    return "65534:65534"


class ContainerSandbox:
    backend_id = "container"
    isolation: Literal["none", "container", "microvm"] = "container"

    def __init__(
        self,
        image: str,
        *,
        root: Path,
        broker: CredentialBroker,
        cli: str = "docker",
        runner: CliRunner | None = None,
        user: str | None = None,
    ) -> None:
        if _IMAGE_RE.fullmatch(image) is None or any(c.isspace() for c in image):
            raise SandboxError("backend_unavailable")  # the image must be pinned by digest
        chosen = user if user is not None else default_user()
        match = _USER_RE.fullmatch(chosen)
        if match is None or int(match.group(1)) == 0 or int(match.group(2)) == 0:
            raise SandboxError("backend_unavailable")  # numeric uid:gid, never root
        self._image = image
        self._cli = cli
        self._runner: CliRunner = runner if runner is not None else SubprocessCliRunner()
        self._user = chosen
        self._detect_rootless = user is None and chosen != "65534:65534"
        self._broker = broker
        self._ws = RunWorkspace(root)
        self._counters: dict[str, int] = {}
        self._names: dict[str, list[str]] = {}

    @property
    def root(self) -> Path:
        return self._ws.root

    # --- argv (pure) --------------------------------------------------------------------------

    def build_create_argv(
        self, handle: SandboxHandle, spec: SandboxSpec, request: ExecRequest, workspace_dir: Path, n: int = 1
    ) -> list[str]:
        base = Path(workspace_dir).resolve()
        in_dir, out_dir = base / "in", base / "out"
        for path in (in_dir, out_dir):
            if _UNSAFE_PATH_RE.search(str(path)):
                raise SandboxError("backend_unavailable")  # cannot be passed safely to --mount
        run_hash = hashlib.sha256(handle.run_id.encode("utf-8")).hexdigest()[:16]
        argv = [
            "create",
            "--pull",
            "never",
            "--name",
            f"rf-sbx-{handle.sandbox_id}-{n}",
            "--label",
            f"{_LABEL_SANDBOX}=1",
            "--label",
            f"{_LABEL_RUN}={run_hash}",
            "--label",
            f"{_LABEL_ID}={handle.sandbox_id}",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            self._user,
            "--ulimit",
            f"fsize={spec.max_output_bytes}",
            "--log-driver",
            "none",
            "--pids-limit",
            str(spec.pids),
            "--memory",
            f"{spec.memory_mb}m",
            "--memory-swap",
            f"{spec.memory_mb}m",
            "--cpus",
            "1",
            "--tmpfs",
            f"/tmp:rw,noexec,nosuid,size={spec.disk_mb}m",
            "--mount",
            f"type=bind,source={in_dir},target=/in,readonly",
            "--mount",
            f"type=bind,source={out_dir},target=/out",
            "--workdir",
            "/out",
        ]
        for key, value in request.env.items():
            argv += ["--env", f"{key}={value}"]
        if request.stdin:
            argv.append("-i")
        return [*argv, self._image, *request.argv]

    # --- port ---------------------------------------------------------------------------------

    async def create(self, run_id: str, scope: Scope, spec: SandboxSpec) -> SandboxHandle:
        handle = await self._ws.create(run_id, scope, spec)
        return handle.model_copy(update={"backend_id": self.backend_id})

    async def stage(self, handle: SandboxHandle, name: str, data: bytes) -> StagedInput:
        return await self._ws.stage(handle, name, data)

    async def execute(self, handle: SandboxHandle, request: ExecRequest) -> ExecResult:
        rec = self._ws._record(handle)
        check_exec_request(request, self._broker)
        spec = rec.spec
        cap = spec.max_stdio_bytes
        if len(request.stdin) > cap:
            raise SandboxError("size_limit")
        n = self._counters.get(handle.sandbox_id, 0) + 1
        self._counters[handle.sandbox_id] = n
        name = f"rf-sbx-{handle.sandbox_id}-{n}"
        await self._resolve_user()
        create_argv = self.build_create_argv(handle, spec, request, rec.directory, n)
        self._names.setdefault(handle.sandbox_id, []).append(name)
        start_argv = [self._cli, "start", "-a", *(["-i"] if request.stdin else []), name]
        begin = time.monotonic()
        try:
            created = await self._runner.run([self._cli, *create_argv], timeout=_ADMIN_TIMEOUT_S)
            if created.returncode != 0:
                raise SandboxError("backend_unavailable")
            started = await self._runner.run(
                start_argv,
                stdin=request.stdin if request.stdin else None,
                timeout=float(spec.wall_s),
                max_bytes=cap + _CAPTURE_MARGIN,
            )
            killed: Literal["none", "timeout", "memory"] = "none"
            if started.timed_out:
                killed = "timeout"
                await self._quiet("kill", name)
            if await self._oom_killed(name):
                killed = "memory"
            wall = time.monotonic() - begin
        finally:
            await self._shielded_quiet("rm", "-f", name)
        # Redact the full capture first, then truncate: truncating first could split a secret.
        stdout, stderr = self._broker.redact(started.stdout), self._broker.redact(started.stderr)
        redacted = stdout != started.stdout or stderr != started.stderr
        return ExecResult(
            exit_code=None if started.timed_out or started.returncode < 0 else started.returncode,
            killed=killed,
            stdout=stdout[:cap],
            stderr=stderr[:cap],
            stdout_truncated=len(stdout) > cap or started.stdout_overflow,
            stderr_truncated=len(stderr) > cap or started.stderr_overflow,
            secret_redacted=redacted,
            wall_s=wall,
        )

    async def collect(self, handle: SandboxHandle) -> list[CollectedOutput]:
        # collect_checked calls `.collect` on what it is given, so pass the workspace (as FakeSandbox does).
        return await collect_checked(self._ws, handle, self._broker)

    async def destroy(self, handle: SandboxHandle) -> DestroyReport:
        rec = self._ws._records.get(handle.sandbox_id)
        if rec is None:
            return DestroyReport(removed=False)  # already destroyed: idempotent no-op
        self._ws._check_identity(handle, rec)
        names = self._names.pop(handle.sandbox_id, [])
        self._counters.pop(handle.sandbox_id, None)
        failed = False
        # If the docker CLI is absent or the daemon is down, ps fails and this reports destroy_failed on purpose:
        # we cannot prove no container is left. The workspace is still removed.
        try:
            for name in names:
                await self._quiet("rm", "-f", name)
            failed = not await self._remove_labelled(handle.sandbox_id)
        except SandboxError:
            failed = True
        finally:
            report = await self._ws.destroy(handle)  # raises destroy_failed itself if files remain
        if failed:
            raise SandboxError("destroy_failed")
        return report

    async def reap_run(self, run_id: str, scope: Scope) -> int:
        # Stored sandbox ids identify workspace directories, never labeled containers.
        if re.fullmatch(r"[0-9a-f]{32}", run_id):
            return await self._ws.reap_run(run_id, scope)
        run_label = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:16]
        label = f"{_LABEL_RUN}={run_label}"
        try:
            result = await self._runner.run(
                [self._cli, "ps", "-a", "-q", "--filter", f"label={label}"], timeout=_ADMIN_TIMEOUT_S
            )
            if result.returncode != 0:
                raise SandboxError("reap_failed")
            ids = result.stdout.decode("ascii", "strict").split()
            if any(re.fullmatch(r"[0-9a-f]{12,64}", container_id) is None for container_id in ids):
                raise SandboxError("reap_failed")
            if ids:
                removed = await self._runner.run([self._cli, "rm", "-f", *ids], timeout=_ADMIN_TIMEOUT_S)
                if removed.returncode != 0:
                    raise SandboxError("reap_failed")
            verify = await self._runner.run(
                [self._cli, "ps", "-a", "-q", "--filter", f"label={label}"], timeout=_ADMIN_TIMEOUT_S
            )
            if verify.returncode != 0 or verify.stdout.strip():
                raise SandboxError("reap_failed")
            workspace_count = await self._ws.reap_run(run_id, scope)
            if await self._ws.reap_run(run_id, scope) != 0:
                raise SandboxError("reap_failed")
            return len(ids) + workspace_count
        except SandboxError:
            raise
        except Exception:
            raise SandboxError("reap_failed") from None

    # --- helpers ------------------------------------------------------------------------------

    async def _resolve_user(self) -> None:
        """Rootless Docker maps the host uid to container root, so a host uid:gid would not own the run dirs
        the way it does on rootful Linux. Detect it once (only when no user was passed) and use 65534:65534."""
        if not self._detect_rootless:
            return
        self._detect_rootless = False
        try:
            res = await self._runner.run(
                [self._cli, "info", "--format", "{{.SecurityOptions}}"], timeout=_ADMIN_TIMEOUT_S
            )
        except SandboxError:
            return  # execute will fail at create with backend_unavailable
        if res.returncode == 0 and b"rootless" in res.stdout:
            self._user = "65534:65534"

    async def _quiet(self, *args: str) -> None:
        try:
            await self._runner.run([self._cli, *args], timeout=_ADMIN_TIMEOUT_S)
        except SandboxError:
            pass

    async def _shielded_quiet(self, *args: str) -> None:
        task = asyncio.ensure_future(self._quiet(*args))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.wait({task})  # let the cleanup finish, then keep cancelling
            raise

    async def _oom_killed(self, name: str) -> bool:
        res = await self._runner.run(
            [self._cli, "inspect", "--format", "{{.State.OOMKilled}}", name], timeout=_ADMIN_TIMEOUT_S
        )
        return res.returncode == 0 and res.stdout.strip() == b"true"

    async def _list_labelled(self, sandbox_id: str) -> list[str] | None:
        res = await self._runner.run(
            [self._cli, "ps", "-a", "-q", "--filter", f"label={_LABEL_ID}={sandbox_id}"], timeout=_ADMIN_TIMEOUT_S
        )
        if res.returncode != 0:
            return None
        return res.stdout.decode("ascii", "replace").split()

    async def _remove_labelled(self, sandbox_id: str) -> bool:
        ids = await self._list_labelled(sandbox_id)
        if ids is None:
            return False
        if ids:
            await self._quiet("rm", "-f", *ids)
            ids = await self._list_labelled(sandbox_id)
        return ids == []


__all__ = ["CliResult", "CliRunner", "ContainerSandbox", "SubprocessCliRunner", "default_user"]
