"""SQL implementation of the approval request repository (ADR-0029)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from rag_foundry_domain.approvals import EFFECTIVE_STATUSES, LIST_LIMIT_MAX, ApprovalRequest
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import ApprovalError, NotFoundError
from rag_foundry_domain.run_events import require_utc
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write

_COLUMNS = """id, tenant_id, project_id, source_id, tool, args_json, args_sha256, call_actor, run_id,
    requested_at, expires_at, status, decided_by, decided_at"""
_ORDER = "ORDER BY requested_at DESC, CAST(id AS text) DESC"
_SCOPE = "tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid)"


def _uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _request(row: Any) -> ApprovalRequest:
    return ApprovalRequest(
        id=str(row["id"]),
        scope=Scope(tenant_id=str(row["tenant_id"]), project_id=str(row["project_id"])),
        source_id=row["source_id"],
        tool=row["tool"],
        args_json=row["args_json"],
        args_sha256=row["args_sha256"],
        call_actor=row["call_actor"],
        run_id=row["run_id"],
        requested_at=row["requested_at"],
        expires_at=row["expires_at"],
        status=row["status"],
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
    )


class SqlApprovalRequestRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _scope_ids(scope: Scope) -> tuple[str, str] | None:
        tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
        return None if tenant is None or project is None else (tenant, project)

    async def create(self, request: ApprovalRequest) -> ApprovalRequest:
        if request.status != "pending" or request.decided_by is not None or request.decided_at is not None:
            raise ValueError("new approval request must be pending")
        ids, rid = self._scope_ids(request.scope), _uuid(request.id)
        if ids is None or rid is None:
            raise ValueError("invalid approval request")
        try:
            async with write(self._session) as session:
                await session.execute(
                    text(f"""INSERT INTO approval_requests ({_COLUMNS})
                        VALUES (CAST(:id AS uuid), CAST(:t AS uuid), CAST(:p AS uuid), :source_id, :tool, :args_json,
                         :sha, :actor, :run_id, :requested_at, :expires_at, 'pending', NULL, NULL)"""),
                    {
                        "id": rid,
                        "t": ids[0],
                        "p": ids[1],
                        "source_id": request.source_id,
                        "tool": request.tool,
                        "args_json": request.args_json,
                        "sha": request.args_sha256,
                        "actor": request.call_actor,
                        "run_id": request.run_id,
                        "requested_at": request.requested_at,
                        "expires_at": request.expires_at,
                    },
                )
        except IntegrityError as exc:
            state = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
            if state in ("23505", "23514"):
                raise ValueError("invalid approval request") from None
            raise
        return request

    async def _fetch(self, session: AsyncSession, scope: Scope, approval_id: str, lock: bool) -> ApprovalRequest:
        ids, rid = self._scope_ids(scope), _uuid(approval_id)
        if ids is None or rid is None:
            raise NotFoundError()
        row = (
            (
                await session.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM approval_requests WHERE {_SCOPE} AND id = CAST(:id AS uuid)"
                        + (" FOR UPDATE" if lock else "")
                    ),
                    {"t": ids[0], "p": ids[1], "id": rid},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise NotFoundError()
        return _request(row)

    async def get(self, scope: Scope, approval_id: str) -> ApprovalRequest:
        async with read(self._session) as session:
            return await self._fetch(session, scope, approval_id, lock=False)

    async def list(
        self, scope: Scope, *, status: str | None = None, now: datetime, limit: int = 50
    ) -> list[ApprovalRequest]:
        require_utc(now)
        if type(limit) is not int or not 1 <= limit <= LIST_LIMIT_MAX:
            raise ValueError("invalid page")
        if status is not None and status not in EFFECTIVE_STATUSES:
            raise ValueError("invalid approval status")
        ids = self._scope_ids(scope)
        if ids is None:
            return []
        params: dict[str, Any] = {"t": ids[0], "p": ids[1], "limit": limit}
        if status is None:
            condition = ""
        elif status == "expired":
            condition = " AND status = 'pending' AND expires_at <= :now"
            params["now"] = now
        elif status == "pending":
            condition = " AND status = 'pending' AND expires_at > :now"
            params["now"] = now
        else:
            condition = " AND status = :status"
            params["status"] = status
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM approval_requests WHERE {_SCOPE}{condition} {_ORDER} LIMIT :limit"
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
        return [_request(row) for row in rows]

    async def find_latest(
        self, scope: Scope, *, source_id: str, tool: str, args_sha256: str, call_actor: str
    ) -> ApprovalRequest | None:
        ids = self._scope_ids(scope)
        if ids is None:
            return None
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM approval_requests WHERE {_SCOPE} "
                            "AND source_id = :source_id AND tool = :tool AND args_sha256 = :sha "
                            f"AND call_actor = :actor {_ORDER} LIMIT 1"
                        ),
                        {
                            "t": ids[0],
                            "p": ids[1],
                            "source_id": source_id,
                            "tool": tool,
                            "sha": args_sha256,
                            "actor": call_actor,
                        },
                    )
                )
                .mappings()
                .one_or_none()
            )
        return None if row is None else _request(row)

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
        require_utc(now)
        async with write(self._session) as session:
            row = await self._fetch(session, scope, approval_id, lock=True)
            if row.status != "pending":
                raise ApprovalError("approval_not_pending")
            if actor == row.call_actor and not allow_self_decision:
                raise ApprovalError("approval_self_decision")
            if now >= row.expires_at:
                raise ApprovalError("approval_expired")  # no write: the stored row stays pending
            if args_sha256 != row.args_sha256:
                raise ApprovalError("approval_args_changed")
            await session.execute(
                text(
                    "UPDATE approval_requests SET status = :status, decided_by = :actor, decided_at = :now "
                    f"WHERE {_SCOPE} AND id = CAST(:id AS uuid)"
                ),
                {
                    "status": "approved" if approve else "rejected",
                    "actor": actor,
                    "now": now,
                    "t": row.scope.tenant_id,
                    "p": row.scope.project_id,
                    "id": row.id,
                },
            )
            return await self._fetch(session, scope, approval_id, lock=False)
