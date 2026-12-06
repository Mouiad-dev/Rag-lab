"""Approval requests for gated tool calls: scoped, argument-bound, expiry computed on read (ADR-0029)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from rag_foundry_domain.documents import Scope
from rag_foundry_domain.run_events import require_utc

ARGS_MAX_BYTES = 16 * 1024
LIST_LIMIT_MAX = 100
STORED_STATUSES = ("pending", "approved", "rejected")
EFFECTIVE_STATUSES = (*STORED_STATUSES, "expired")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def check_args(args_json: str, args_sha256: str) -> None:
    if not isinstance(args_json, str) or len(args_json.encode("utf-8", "replace")) > ARGS_MAX_BYTES:
        raise ValueError("invalid approval args")
    if not isinstance(args_sha256, str) or not _SHA256.fullmatch(args_sha256):
        raise ValueError("invalid approval args hash")


@dataclass(frozen=True)
class ApprovalRequest:
    id: str
    scope: Scope
    source_id: str
    tool: str
    args_json: str
    args_sha256: str
    call_actor: str
    run_id: str | None
    requested_at: datetime
    expires_at: datetime
    status: str = "pending"
    decided_by: str | None = None
    decided_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.status not in STORED_STATUSES:
            raise ValueError("invalid approval status")
        check_args(self.args_json, self.args_sha256)
        require_utc(self.requested_at)
        require_utc(self.expires_at)
        if self.decided_at is not None:
            require_utc(self.decided_at)

    def effective_status(self, now: datetime) -> str:
        require_utc(now)
        if self.status == "pending" and now >= self.expires_at:
            return "expired"
        return self.status

    def decision_valid(self, now: datetime) -> bool:
        require_utc(now)
        return self.status == "approved" and now < self.expires_at


@runtime_checkable
class ApprovalRequestRepository(Protocol):
    async def create(self, request: ApprovalRequest) -> ApprovalRequest: ...

    async def get(self, scope: Scope, approval_id: str) -> ApprovalRequest: ...

    async def list(
        self, scope: Scope, *, status: str | None = None, now: datetime, limit: int = 50
    ) -> list[ApprovalRequest]: ...

    async def find_latest(
        self, scope: Scope, *, source_id: str, tool: str, args_sha256: str, call_actor: str
    ) -> ApprovalRequest | None: ...

    async def decide(
        self,
        scope: Scope,
        approval_id: str,
        *,
        approve: bool,
        args_sha256: str,
        actor: str,
        now: datetime,
        allow_self_decision: bool = False,
    ) -> ApprovalRequest:
        """Raises approval_self_decision when actor is the requester and self-decision is not allowed (ADR-0030 D5)."""
        ...
