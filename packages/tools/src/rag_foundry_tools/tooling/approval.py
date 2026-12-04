"""Argument-bound approval records and store port."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from rag_foundry_domain.documents import Scope

from rag_foundry_tools.tooling.canonical import args_sha256
from rag_foundry_tools.tooling.errors import ToolError


@dataclass(frozen=True)
class ApprovalDecision:
    approval_id: str
    source_id: str
    tool: str
    args_sha256: str
    actor: str
    scope: Scope
    expires_at: datetime


class ApprovalStore(Protocol):
    def get(self, approval_id: str) -> ApprovalDecision | None: ...

    def put(self, decision: ApprovalDecision) -> None: ...


class InMemoryApprovalStore:
    def __init__(self) -> None:
        self._decisions: dict[str, ApprovalDecision] = {}

    def get(self, approval_id: str) -> ApprovalDecision | None:
        return self._decisions.get(approval_id)

    def put(self, decision: ApprovalDecision) -> None:
        self._decisions[decision.approval_id] = decision


def check(
    decision: ApprovalDecision,
    source_id: str,
    tool: str,
    args: object,
    actor: str,
    scope: Scope,
    now: datetime,
) -> None:
    if (
        now.tzinfo is None
        or now.utcoffset() != timedelta(0)
        or decision.expires_at.tzinfo is None
        or decision.expires_at.utcoffset() != timedelta(0)
    ):
        raise ToolError("approval_invalid")
    try:
        bound_args = args_sha256(args)  # type: ignore[arg-type]
    except ToolError as exc:
        raise ToolError("approval_invalid") from exc
    if (
        decision.source_id != source_id
        or decision.tool != tool
        or decision.args_sha256 != bound_args
        or decision.actor != actor
        or decision.scope != scope
        or decision.expires_at <= now
    ):
        raise ToolError("approval_invalid")
