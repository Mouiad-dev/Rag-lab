"""Per-run on-disk workspace: staged inputs in, declared outputs out, always removable.

This is file-level hygiene (names, symlinks, caps, cleanup). It is NOT code isolation (ADR-0025).
"""

import hashlib
import json
import os
import re
import shutil
import stat
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Literal

from rag_foundry_domain.documents import Scope

from rag_foundry_sandbox.errors import SandboxError
from rag_foundry_sandbox.ports import (
    CollectedOutput,
    DestroyReport,
    SandboxHandle,
    SandboxSpec,
    StagedInput,
)

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)
_POSIX = os.name == "posix"
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)  # a swapped-in FIFO must not block open; fstat then rejects it
_SANDBOX_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def _scope_hash(scope: Scope) -> str:
    canonical = f"{scope.tenant_id}:{scope.project_id}".encode("ascii")
    return hashlib.sha256(canonical).hexdigest()


def check_name(name: str) -> str:
    """Return the name if it is a safe single path component, else raise invalid_name."""
    if not isinstance(name, str) or _NAME_RE.fullmatch(name) is None:
        raise SandboxError("invalid_name")
    if name in {".", ".."} or name.endswith((".", " ")):
        raise SandboxError("invalid_name")
    if name.split(".", 1)[0].upper() in _RESERVED:
        raise SandboxError("invalid_name")
    return name


@dataclass
class _Record:
    run_id: str
    scope: Scope
    spec: SandboxSpec
    directory: Path
    staged_total: int = 0
    staged_names: set[str] = field(default_factory=set)


class RunWorkspace:
    """Implements the async Sandbox port for files only; `execute` is unavailable here."""

    backend_id = "workspace"
    isolation: Literal["none", "container", "microvm"] = "none"

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self._records: dict[str, _Record] = {}

    # --- port ---------------------------------------------------------------------------------

    async def create(self, run_id: str, scope: Scope, spec: SandboxSpec) -> SandboxHandle:
        for declared in spec.declared_outputs:
            check_name(declared)
        handle = SandboxHandle(run_id=run_id, scope=scope, backend_id=self.backend_id)
        self.root.mkdir(parents=True, exist_ok=True)
        directory = self.root / handle.sandbox_id
        marker = self.root / f"{handle.sandbox_id}.owner"
        owner = json.dumps(
            {"run_id": run_id, "scope_hash": _scope_hash(scope)}, ensure_ascii=True, sort_keys=True
        ).encode("ascii")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY
        try:
            fd = os.open(marker, flags, 0o600)
        except OSError:
            raise SandboxError("create_failed") from None
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(owner)
            directory.mkdir(mode=0o700)
        except BaseException:
            try:
                marker.unlink()
            except OSError:
                pass
            raise
        (directory / "in").mkdir(mode=0o700)
        (directory / "out").mkdir(mode=0o700)
        self._records[handle.sandbox_id] = _Record(run_id, scope, spec, directory)
        return handle

    async def stage(self, handle: SandboxHandle, name: str, data: bytes) -> StagedInput:
        rec = self._record(handle)
        path = self._join(rec, "in", name)
        if len(data) > rec.spec.max_stage_bytes or rec.staged_total + len(data) > rec.spec.max_stage_total_bytes:
            raise SandboxError("size_limit")
        if name in rec.staged_names:
            raise SandboxError("invalid_name")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY
        try:
            fd = os.open(path, flags, 0o600)
        except FileExistsError:
            raise SandboxError("invalid_name") from None
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        rec.staged_total += len(data)
        rec.staged_names.add(name)
        return StagedInput(name=name, size=len(data), sha256=hashlib.sha256(data).hexdigest())

    async def execute(self, handle: SandboxHandle, request: Any) -> Any:
        self._record(handle)
        raise SandboxError("backend_unavailable")

    async def collect(self, handle: SandboxHandle) -> list[CollectedOutput]:
        rec = self._record(handle)
        cap = rec.spec.max_output_bytes
        outputs: list[CollectedOutput] = []
        for name in rec.spec.declared_outputs:
            path = self._join(rec, "out", name)
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                continue
            self._check_regular(st, cap)
            try:
                fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_BINARY | _O_NONBLOCK)
            except OSError:
                raise SandboxError("symlink_refused") from None
            with os.fdopen(fd, "rb") as fh:
                self._check_regular(os.fstat(fh.fileno()), cap)
                data = fh.read(cap + 1)
            if len(data) > cap:
                raise SandboxError("size_limit")
            outputs.append(
                CollectedOutput(name=name, size=len(data), sha256=hashlib.sha256(data).hexdigest(), data=data)
            )
        return outputs

    async def destroy(self, handle: SandboxHandle) -> DestroyReport:
        rec = self._records.get(handle.sandbox_id)
        if rec is None:
            return DestroyReport(removed=False)  # already destroyed: idempotent no-op
        self._check_identity(handle, rec)
        dropped = self._count_undeclared(rec)
        handler = partial(self._on_rmtree_error, rec.directory)
        for _attempt in range(2):
            shutil.rmtree(rec.directory, onexc=handler)
            if not os.path.lexists(rec.directory):
                break
        if os.path.lexists(rec.directory):
            raise SandboxError("destroy_failed")
        try:
            (self.root / f"{handle.sandbox_id}.owner").unlink()
        except FileNotFoundError:
            pass
        except OSError:
            raise SandboxError("destroy_failed") from None
        del self._records[handle.sandbox_id]
        return DestroyReport(removed=True, dropped_undeclared=dropped)

    async def reap_run(self, run_id: str, scope: Scope) -> int:
        """Remove only directly owned sandbox directories and matching orphan markers."""
        try:
            root_stat = os.lstat(self.root)
        except FileNotFoundError:
            return 0
        if not stat.S_ISDIR(root_stat.st_mode) or self._is_reparse_point(root_stat):
            raise SandboxError("reap_failed")
        removed = 0
        try:
            with os.scandir(self.root) as entries:
                names = [entry.name for entry in entries]
        except OSError:
            raise SandboxError("reap_failed") from None
        wanted = {"run_id": run_id, "scope_hash": _scope_hash(scope)}
        for name in names:
            if not name.endswith(".owner"):
                continue
            sandbox_id = name[:-6]
            if _SANDBOX_ID_RE.fullmatch(sandbox_id) is None:
                continue
            marker = self.root / name
            try:
                metadata = os.lstat(marker)
                if not stat.S_ISREG(metadata.st_mode):
                    continue
                fd = os.open(marker, os.O_RDONLY | _O_NOFOLLOW | _O_BINARY | _O_NONBLOCK)
                with os.fdopen(fd, "rb") as fh:
                    opened = os.fstat(fh.fileno())
                    if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
                        metadata.st_dev,
                        metadata.st_ino,
                    ):
                        continue
                    owner = json.loads(fh.read(4097).decode("ascii"))
                if not isinstance(owner, dict) or not (
                    owner == wanted or (owner.get("scope_hash") == wanted["scope_hash"] and sandbox_id == run_id)
                ):
                    continue
                directory = self.root / sandbox_id
                try:
                    dst = os.lstat(directory)
                except FileNotFoundError:
                    marker.unlink()
                    removed += 1
                    continue
                if self._is_reparse_point(dst):
                    raise SandboxError("reap_failed")
                if not stat.S_ISDIR(dst.st_mode):
                    continue
                shutil.rmtree(directory, onexc=partial(self._on_rmtree_error, directory))
                if os.path.lexists(directory):
                    raise SandboxError("reap_failed")
                marker.unlink()
                self._records.pop(sandbox_id, None)
                removed += 1
            except SandboxError:
                raise
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                raise SandboxError("reap_failed") from None
        return removed

    # --- helpers ------------------------------------------------------------------------------

    def _record(self, handle: SandboxHandle) -> _Record:
        rec = self._records.get(handle.sandbox_id)
        if rec is None:
            raise SandboxError("sandbox_gone")
        self._check_identity(handle, rec)
        return rec

    @staticmethod
    def _check_identity(handle: SandboxHandle, rec: _Record) -> None:
        if handle.scope != rec.scope or handle.run_id != rec.run_id:
            raise SandboxError("scope_mismatch")

    @staticmethod
    def _join(rec: _Record, sub: str, name: str) -> Path:
        check_name(name)
        base = rec.directory.resolve()
        path = base / sub / name
        try:
            # Resolve the parent only: a leaf symlink is refused later by the lstat check, not followed here.
            path.parent.resolve().relative_to(base)
        except ValueError:
            raise SandboxError("path_escape") from None
        return path

    @staticmethod
    def _check_regular(st: os.stat_result, cap: int) -> None:
        if stat.S_ISLNK(st.st_mode):
            raise SandboxError("symlink_refused")
        if not stat.S_ISREG(st.st_mode):
            raise SandboxError("not_regular_file")
        if _POSIX and st.st_nlink != 1:
            raise SandboxError("not_regular_file")
        if st.st_size > cap:
            raise SandboxError("size_limit")

    @staticmethod
    def _count_undeclared(rec: _Record) -> int:
        declared = set(rec.spec.declared_outputs)
        try:
            with os.scandir(rec.directory / "out") as it:
                return sum(1 for entry in it if entry.name not in declared)
        except OSError:
            return 0

    @staticmethod
    def _within(directory: Path, path: str) -> bool:
        try:
            return os.path.commonpath([os.path.abspath(directory), os.path.abspath(path)]) == os.path.abspath(directory)
        except ValueError:
            return False

    @staticmethod
    def _is_reparse_point(st: os.stat_result) -> bool:
        return bool(getattr(st, "st_reparse_tag", 0))

    @staticmethod
    def _on_rmtree_error(directory: Path, func: Any, path: str, exc: BaseException) -> None:
        """Clear read-only bits on real files/dirs under `directory` only (never a symlink), retry removals once."""
        try:
            if not RunWorkspace._within(directory, path):
                return
            st = os.lstat(path)
            if not stat.S_ISLNK(st.st_mode) and not RunWorkspace._is_reparse_point(st):
                os.chmod(path, 0o700 if stat.S_ISDIR(st.st_mode) else 0o600)
            parent = os.path.dirname(path)
            if RunWorkspace._within(directory, parent):
                pst = os.lstat(parent)
                if stat.S_ISDIR(pst.st_mode) and not RunWorkspace._is_reparse_point(pst):
                    os.chmod(parent, 0o700)
            if func in (os.unlink, os.remove, os.rmdir):
                func(path)
        except Exception:
            pass  # destroy() verifies removal and reports destroy_failed without any path
