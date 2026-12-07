"""Turn write tool calls into real approval requests; approved ones run through the inner guard.

Use `approving(...)` to build the gate: it creates one `InMemoryApprovalStore` and gives it both to the inner
source (through `inner_factory`) and to the gate, so the decision the gate loads is the one the guard reads.
Calls fail explicitly (`approval_pending`, `approval_denied`, `approval_expired`) and are resumed by re-running
the same call after a human decided. Nothing here logs arguments.
"""

import hashlib
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta

from rag_foundry_domain.approvals import ARGS_MAX_BYTES, ApprovalRequest
from rag_foundry_domain.documents import Scope, new_id
from rag_foundry_domain.uow import UnitOfWorkFactory

from rag_foundry_tools.tooling.approval import ApprovalDecision, InMemoryApprovalStore
from rag_foundry_tools.tooling.canonical import canonical_args, schema_sha256
from rag_foundry_tools.tooling.errors import ToolError
from rag_foundry_tools.tooling.guard import _validate_args
from rag_foundry_tools.tooling.ports import ToolSource
from rag_foundry_tools.tooling.result import ToolResult
from rag_foundry_tools.tooling.spec import ToolDescriptor

_FACTORY_KEY = object()


class ApprovingToolSource:
    """Do not construct directly; use `approving(...)`."""

    def __init__(
        self,
        inner: ToolSource,
        *,
        uow: UnitOfWorkFactory,
        approvals: InMemoryApprovalStore,
        run_id: str | None,
        clock: Callable[[], datetime],
        ttl_s: int = 900,
        _key: object = None,
    ) -> None:
        if _key is not _FACTORY_KEY:
            raise TypeError("use approving() to build ApprovingToolSource")
        if getattr(inner, "_approvals", None) is not approvals:
            raise ToolError("approval_not_configured")
        if type(ttl_s) is not int or ttl_s <= 0:
            raise ValueError("invalid approval ttl")
        self._inner = inner
        self._uow = uow
        self._approvals = approvals
        self._run_id = run_id
        self._clock = clock
        self._ttl = timedelta(seconds=ttl_s)
        self.source_id = inner.source_id
        self.scope = inner.scope

    def list_tools(self) -> tuple[ToolDescriptor, ...]:
        return self._inner.list_tools()

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() != timedelta(0):
            raise ToolError("approval_invalid")
        return now

    async def _create_request(self, scope: Scope, actor: str, name: str, args_json: str, digest: str) -> str:
        now = self._now()
        request = ApprovalRequest(
            id=new_id(),
            scope=scope,
            source_id=self.source_id,
            tool=name,
            args_json=args_json,
            args_sha256=digest,
            call_actor=actor,
            run_id=self._run_id,
            requested_at=now,
            expires_at=now + self._ttl,
        )
        async with self._uow() as uow:
            await uow.approvals.create(request)
            await uow.commit()
        return request.id

    async def call(
        self,
        scope: Scope,
        actor: str,
        name: str,
        args: Mapping[str, object],
        *,
        approval_id: str | None = None,
    ) -> ToolResult:
        descriptor = next((d for d in self._inner.list_tools() if d.name == name), None)
        if descriptor is None or descriptor.read_only:
            return await self._inner.call(scope, actor, name, args, approval_id=approval_id)
        if not isinstance(actor, str) or not actor:
            raise ToolError("actor_required")
        if scope != self.scope:
            raise ToolError("tool_scope_mismatch")
        if descriptor.input_schema_sha256 != schema_sha256(descriptor.input_schema):
            raise ToolError("tool_schema_changed")
        if not isinstance(args, Mapping):
            raise ToolError("tool_args_invalid")
        frozen = dict(args)  # snapshot: validated, hashed and run are the same object
        _validate_args(descriptor.input_schema, frozen)
        encoded = canonical_args(frozen)
        if len(encoded) > ARGS_MAX_BYTES:
            raise ToolError("tool_args_invalid")
        args_json = encoded.decode("ascii")
        digest = hashlib.sha256(encoded).hexdigest()
        async with self._uow(read_only=True) as uow:
            latest = await uow.approvals.find_latest(
                scope, source_id=self.source_id, tool=name, args_sha256=digest, call_actor=actor
            )
        if latest is None:
            new = await self._create_request(scope, actor, name, args_json, digest)
            raise ToolError("approval_pending", approval_id=new)
        now = self._now()
        if latest.status == "rejected":
            raise ToolError("approval_denied", approval_id=latest.id)
        if now >= latest.expires_at:
            new = await self._create_request(scope, actor, name, args_json, digest)
            raise ToolError("approval_expired", approval_id=new)
        if latest.status == "pending":
            raise ToolError("approval_pending", approval_id=latest.id)
        self._approvals.put(
            ApprovalDecision(
                approval_id=latest.id,
                source_id=latest.source_id,
                tool=latest.tool,
                args_sha256=latest.args_sha256,
                actor=latest.call_actor,
                scope=latest.scope,
                expires_at=latest.expires_at,
            )
        )
        return await self._inner.call(scope, actor, name, frozen, approval_id=latest.id)


def approving(
    inner_factory: Callable[[InMemoryApprovalStore], ToolSource],
    *,
    uow: UnitOfWorkFactory,
    run_id: str | None,
    clock: Callable[[], datetime],
    ttl_s: int = 900,
) -> ApprovingToolSource:
    """Build the inner source with the gate's own approval store so both share one store.

    The inner source must also use the same clock as the gate.
    """
    store = InMemoryApprovalStore()
    inner = inner_factory(store)
    return ApprovingToolSource(
        inner, uow=uow, approvals=store, run_id=run_id, clock=clock, ttl_s=ttl_s, _key=_FACTORY_KEY
    )
