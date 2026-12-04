"""Exec request policy, isolation floor and the shared output leak check (all backends)."""

import re

from rag_foundry_sandbox.broker import CredentialBroker
from rag_foundry_sandbox.errors import SandboxError
from rag_foundry_sandbox.ports import CollectedOutput, ExecRequest, Sandbox, SandboxHandle

# Deliberately broad: also refuses harmless names such as AUTHOR or MONKEY. Over-refusing is intended.
_SECRET_KEY_RE = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)")
_ORDER = {"none": 0, "container": 1, "microvm": 2}


def check_exec_request(request: ExecRequest, broker: CredentialBroker) -> None:
    for key in request.env:
        if key in broker.names or _SECRET_KEY_RE.search(key):
            raise SandboxError("secret_in_env")
    for item in (*request.argv, *request.env.values()):
        if broker.leaks(item):
            raise SandboxError("secret_in_env")
    if broker.leaks(request.stdin):
        raise SandboxError("secret_in_env")


def require_isolation(sandbox: Sandbox, minimum: str) -> None:
    if minimum not in _ORDER or _ORDER.get(sandbox.isolation, -1) < _ORDER[minimum]:
        raise SandboxError("isolation_insufficient")


async def collect_checked(sandbox: Sandbox, handle: SandboxHandle, broker: CredentialBroker) -> list[CollectedOutput]:
    """Collect declared outputs and refuse any that contain a brokered secret."""
    outputs = await sandbox.collect(handle)
    for out in outputs:
        if broker.leaks(out.data):
            raise SandboxError("secret_in_output")
    return outputs
