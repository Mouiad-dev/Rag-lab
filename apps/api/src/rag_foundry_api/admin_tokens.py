"""Admin token API (ADR-0030 D2, RD2, RD3): create (token shown once), list, revoke.

Tenant scope and the project subset rule come only from ``AuthContext``. The raw token appears only in the
create response body (``Cache-Control: no-store``); it is never stored, listed or logged.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Literal

from fastapi import FastAPI, Response
from pydantic import BaseModel, ConfigDict, Field
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.auth import ApiToken, AuthAuditEntry
from rag_foundry_domain.documents import new_id

from rag_foundry_api.approvals import ClockDep
from rag_foundry_api.auth import Auth, AuthContext
from rag_foundry_api.deps import UowDep
from rag_foundry_api.errors import api_error
from rag_foundry_api.tokens import DEFAULT_DAYS, MAX_DAYS, new_token

_NOT_FOUND = (404, "not_found", "not found")
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_ACTOR_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,127}$"


class TokenView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    public_id: str
    actor_id: str
    role: Literal["member", "admin"]
    project_ids: list[str]
    created_at: datetime
    created_by: str
    expires_at: datetime
    revoked_at: datetime | None


class CreatedTokenView(TokenView):
    token: str


class CreateTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(pattern=_ACTOR_PATTERN)
    role: Literal["member", "admin"]
    project_ids: list[str] = Field(min_length=1, max_length=100)
    days: int = Field(default=DEFAULT_DAYS, ge=1, le=MAX_DAYS)


def _view(row: ApiToken) -> TokenView:
    return TokenView(
        id=row.id,
        public_id=row.public_id,
        actor_id=row.actor_id,
        role=row.role,  # type: ignore[arg-type]
        project_ids=list(row.project_ids),
        created_at=row.created_at,
        created_by=row.created_by,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
    )


def _require_admin(auth: AuthContext) -> None:
    if "admin" not in auth.roles:
        raise api_error(403, "admin_required", "admin role required")


def _visible(auth: AuthContext, row: ApiToken) -> bool:
    return set(row.project_ids) <= set(auth.project_ids)


def _require_uow(uow: UowDep):
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return uow


async def create_token(
    body: CreateTokenRequest, auth: Auth, uow: UowDep, clock: ClockDep, response: Response
) -> CreatedTokenView:
    _require_admin(auth)
    if auth.mode == "dev":
        raise api_error(409, "admin_tokens_dev_mode", "tokens cannot be created in dev mode")
    if not set(body.project_ids) <= set(auth.project_ids):
        raise api_error(403, "admin_scope", "project outside your scope")
    factory = _require_uow(uow)
    now = clock()
    raw, public_id, sha256 = new_token()
    try:
        row = ApiToken(
            id=new_id(),
            public_id=public_id,
            sha256=sha256,
            tenant_id=auth.tenant_id,
            project_ids=tuple(body.project_ids),
            actor_id=body.actor_id,
            role=body.role,
            created_by=auth.actor_id,
            created_at=now,
            expires_at=now + timedelta(days=body.days),
        )
    except ValueError:
        raise api_error(422, "validation_error", "request validation failed") from None
    async with factory() as unit:
        clash = await unit.users.find_by_username(body.actor_id)
        if clash is not None and clash.tenant_id == auth.tenant_id:
            raise api_error(409, "actor_taken", "actor id is used by a user")
        await unit.tokens.create(row)
        await unit.auth_audit.append(
            AuthAuditEntry(
                id=new_id(),
                tenant_id=auth.tenant_id,
                action="token_created",
                actor=auth.actor_id,
                at=now,
                token_id=row.id,
            )
        )
        await unit.commit()
    response.headers["Cache-Control"] = "no-store"
    return CreatedTokenView(**_view(row).model_dump(), token=raw)


async def list_tokens(auth: Auth, uow: UowDep) -> list[TokenView]:
    _require_admin(auth)
    factory = _require_uow(uow)
    async with factory(read_only=True) as unit:
        rows = await unit.tokens.list(auth.tenant_id)
    return [_view(row) for row in rows if _visible(auth, row)]


async def revoke_token(token_id: str, auth: Auth, uow: UowDep, clock: ClockDep) -> TokenView:
    _require_admin(auth)
    factory = _require_uow(uow)
    if not _ID.fullmatch(token_id):
        raise api_error(*_NOT_FOUND)
    now = clock()
    try:
        async with factory() as unit:
            row = await unit.tokens.get(auth.tenant_id, token_id)
            if not _visible(auth, row):
                raise NotFoundError()
            updated = await unit.tokens.revoke(auth.tenant_id, token_id, auth.actor_id, now)
            if row.revoked_at is None:
                await unit.auth_audit.append(
                    AuthAuditEntry(
                        id=new_id(),
                        tenant_id=auth.tenant_id,
                        action="token_revoked",
                        actor=auth.actor_id,
                        at=now,
                        token_id=row.id,
                    )
                )
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    return _view(updated)


def register_admin_token_routes(app: FastAPI) -> None:
    base = "/api/v1/admin/tokens"
    app.add_api_route(base, create_token, methods=["POST"], response_model=CreatedTokenView, status_code=201)
    app.add_api_route(base, list_tokens, methods=["GET"], response_model=list[TokenView])
    app.add_api_route(base + "/{token_id}/revoke", revoke_token, methods=["POST"], response_model=TokenView)
