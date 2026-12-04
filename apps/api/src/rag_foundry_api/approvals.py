"""Approval requests for gated tool calls: list and decide (ADR-0029 D6).

Requester != approver is NOT enforced: there is one local-dev actor until P10.1 (open item).
Tool arguments are returned as the stored text and are never logged.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query
from pydantic import BaseModel, ConfigDict, Field
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.approvals import ApprovalRequest
from rag_foundry_domain.errors import ApprovalError

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import UowDep
from rag_foundry_api.errors import api_error

_NOT_FOUND = (404, "not_found", "not found")
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def utc_now() -> datetime:
    return datetime.now(UTC)


def get_clock() -> Callable[[], datetime]:
    return utc_now


ClockDep = Annotated[Callable[[], datetime], Depends(get_clock)]


class ApprovalView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    source_id: str
    tool: str
    args_json: str
    args_sha256: str
    call_actor: str
    run_id: str | None
    requested_at: datetime
    expires_at: datetime
    status: Literal["pending", "approved", "rejected", "expired"]
    decided_by: str | None
    decided_at: datetime | None


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    args_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _view(row: ApprovalRequest, now: datetime) -> ApprovalView:
    return ApprovalView(
        id=row.id,
        source_id=row.source_id,
        tool=row.tool,
        args_json=row.args_json,
        args_sha256=row.args_sha256,
        call_actor=row.call_actor,
        run_id=row.run_id,
        requested_at=row.requested_at,
        expires_at=row.expires_at,
        status=row.effective_status(now),  # type: ignore[arg-type]
        decided_by=row.decided_by,
        decided_at=row.decided_at,
    )


def _require_uow(uow: UowDep):
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return uow


async def list_approvals(
    project_id: str,
    auth: Auth,
    uow: UowDep,
    clock: ClockDep,
    status: Literal["pending", "approved", "rejected", "expired"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ApprovalView]:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    now = clock()
    async with factory(read_only=True) as unit:
        rows = await unit.approvals.list(scope, status=status, now=now, limit=limit)
    return [_view(row, now) for row in rows]


async def decide_approval(
    project_id: str, approval_id: str, body: ApprovalDecisionRequest, auth: Auth, uow: UowDep, clock: ClockDep
) -> ApprovalView:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    if not _ID.fullmatch(approval_id):
        raise api_error(*_NOT_FOUND)
    now = clock()
    try:
        async with factory() as unit:
            row = await unit.approvals.decide(
                scope,
                approval_id,
                approve=body.decision == "approve",
                args_sha256=body.args_sha256,
                actor=auth.actor_id,
                now=now,
            )
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    except ApprovalError as error:
        raise api_error(409, error.code, error.code.replace("_", " ")) from None
    return _view(row, now)


def register_approval_routes(app: FastAPI) -> None:
    base = "/api/v1/projects/{project_id}/approvals"
    app.add_api_route(base, list_approvals, methods=["GET"], response_model=list[ApprovalView])
    app.add_api_route(base + "/{approval_id}/decision", decide_approval, methods=["POST"], response_model=ApprovalView)
