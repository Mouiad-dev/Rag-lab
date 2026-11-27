"""Host-side credential broker: secrets are used on the host and never enter a sandbox.

Leak detection is a best-effort literal UTF-8 match; other encodings (UTF-16, base64, ...) pass.
"""

import os
from collections.abc import Awaitable, Callable, Mapping
from typing import TypeVar

from rag_foundry_sandbox.errors import SandboxError

T = TypeVar("T")
_MIN_LEN = 8
_MASK = b"[REDACTED]"


class CredentialBroker:
    def __init__(self, names: frozenset[str], environ: Mapping[str, str] = os.environ) -> None:
        self._names = frozenset(names)
        self._values: dict[str, str] = {}
        for name in self._names:
            value = environ.get(name)
            if value is None or value == "":
                continue
            if len(value) < _MIN_LEN:
                raise SandboxError("backend_unavailable")  # too short to leak-check reliably
            self._values[name] = value

    @property
    def names(self) -> frozenset[str]:
        return self._names

    def has(self, name: str) -> bool:
        return name in self._values

    async def use(self, name: str, fn: Callable[[str], Awaitable[T]]) -> T:
        value = self._values.get(name)
        if value is None:
            raise SandboxError("backend_unavailable")
        try:
            return await fn(value)
        finally:
            del value  # do not keep the secret in frame locals after fn raises

    def _needles(self) -> list[bytes]:
        return sorted((v.encode("utf-8") for v in self._values.values()), key=len, reverse=True)

    def leaks(self, data: str | bytes) -> bool:
        raw = data.encode("utf-8") if isinstance(data, str) else data
        return any(n in raw for n in self._needles())

    def redact(self, data: str | bytes) -> bytes:
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        for needle in self._needles():
            raw = raw.replace(needle, _MASK)
        return raw

    def __repr__(self) -> str:
        return f"CredentialBroker(names={sorted(self._names)!r})"
