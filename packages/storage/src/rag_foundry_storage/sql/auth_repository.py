"""SQL implementations of the token, auth audit and project auth policy repositories (ADR-0030).

Only token digests are stored. Every query except `find_by_digest` carries tenant scope.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from rag_foundry_domain.auth import (
    AUDIT_LIMIT_MAX,
    ApiToken,
    AuthAuditEntry,
    ProjectAuthPolicy,
    check_actor,
    is_sha256_digest,
)
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.run_events import require_utc
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write

_TOKEN_COLUMNS = """id, public_id, sha256, tenant_id, project_ids, actor_id, role, created_by, created_at,
    expires_at, revoked_at, revoked_by"""
_AUDIT_COLUMNS = "id, tenant_id, action, actor, at, token_id, project_id, allow_self_approval, user_id"


def _uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _opt(value: object) -> str | None:
    return None if value is None else str(value)


def _token(row: Any) -> ApiToken:
    return ApiToken(
        id=str(row["id"]),
        public_id=row["public_id"],
        sha256=row["sha256"],
        tenant_id=str(row["tenant_id"]),
        project_ids=tuple(str(p) for p in row["project_ids"]),
        actor_id=row["actor_id"],
        role=row["role"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        revoked_at=row["revoked_at"],
        revoked_by=row["revoked_by"],
    )


def _constraint_failure(exc: IntegrityError, message: str) -> Exception:
    state = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    return ValueError(message) if state in ("23505", "23514") else exc


class SqlApiTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, token: ApiToken) -> ApiToken:
        if token.revoked_at is not None:
            raise ValueError("new token must not be revoked")
        try:
            async with write(self._session) as session:
                await session.execute(
                    text(f"""INSERT INTO api_tokens ({_TOKEN_COLUMNS})
                        VALUES (CAST(:id AS uuid), :public_id, :sha, CAST(:t AS uuid), :projects, :actor, :role,
                         :created_by, :created_at, :expires_at, NULL, NULL)"""),
                    {
                        "id": token.id,
                        "public_id": token.public_id,
                        "sha": token.sha256,
                        "t": token.tenant_id,
                        "projects": [uuid.UUID(p) for p in token.project_ids],
                        "actor": token.actor_id,
                        "role": token.role,
                        "created_by": token.created_by,
                        "created_at": token.created_at,
                        "expires_at": token.expires_at,
                    },
                )
        except IntegrityError as exc:
            raise _constraint_failure(exc, "invalid api token") from None
        return token

    async def find_by_digest(self, sha256: str) -> ApiToken | None:
        """The only unscoped read; revoked and expired rows are returned unchanged."""
        if not is_sha256_digest(sha256):
            return None
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(f"SELECT {_TOKEN_COLUMNS} FROM api_tokens WHERE sha256 = :sha"), {"sha": sha256}
                    )
                )
                .mappings()
                .one_or_none()
            )
        return None if row is None else _token(row)

    async def actor_exists(self, tenant_id: str, actor_id: str) -> bool:
        tenant = _uuid(tenant_id)
        if tenant is None:
            return False
        try:
            check_actor(actor_id)
        except ValueError:
            return False
        async with read(self._session) as session:
            return bool(
                await session.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM api_tokens WHERE tenant_id = CAST(:t AS uuid) "
                        "AND actor_id = :actor)"
                    ),
                    {"t": tenant, "actor": actor_id},
                )
            )

    async def _fetch(self, session: AsyncSession, tenant_id: str, token_id: str, lock: bool) -> ApiToken:
        tenant, tid = _uuid(tenant_id), _uuid(token_id)
        if tenant is None or tid is None:
            raise NotFoundError()
        row = (
            (
                await session.execute(
                    text(
                        f"SELECT {_TOKEN_COLUMNS} FROM api_tokens "
                        "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:id AS uuid)"
                        + (" FOR UPDATE" if lock else "")
                    ),
                    {"t": tenant, "id": tid},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise NotFoundError()
        return _token(row)

    async def get(self, tenant_id: str, token_id: str) -> ApiToken:
        async with read(self._session) as session:
            return await self._fetch(session, tenant_id, token_id, lock=False)

    async def list(self, tenant_id: str) -> list[ApiToken]:
        tenant = _uuid(tenant_id)
        if tenant is None:
            return []
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_TOKEN_COLUMNS} FROM api_tokens WHERE tenant_id = CAST(:t AS uuid) "
                            "ORDER BY created_at DESC, CAST(id AS text) DESC"
                        ),
                        {"t": tenant},
                    )
                )
                .mappings()
                .all()
            )
        return [_token(row) for row in rows]

    async def revoke(self, tenant_id: str, token_id: str, actor: str, now: datetime) -> ApiToken:
        require_utc(now)
        check_actor(actor)
        async with write(self._session) as session:
            row = await self._fetch(session, tenant_id, token_id, lock=True)
            if row.revoked_at is not None:
                return row
            await session.execute(
                text(
                    "UPDATE api_tokens SET revoked_at = :now, revoked_by = :actor "
                    "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:id AS uuid)"
                ),
                {"now": now, "actor": actor, "t": row.tenant_id, "id": row.id},
            )
            return await self._fetch(session, tenant_id, token_id, lock=False)


class SqlAuthAuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(self, entry: AuthAuditEntry) -> AuthAuditEntry:
        try:
            async with write(self._session) as session:
                await session.execute(
                    text(f"""INSERT INTO auth_audit ({_AUDIT_COLUMNS})
                        VALUES (CAST(:id AS uuid), CAST(:t AS uuid), :action, :actor, :at,
                         CAST(:token_id AS uuid), CAST(:project_id AS uuid), :allow, CAST(:user_id AS uuid))"""),
                    {
                        "id": entry.id,
                        "t": entry.tenant_id,
                        "action": entry.action,
                        "actor": entry.actor,
                        "at": entry.at,
                        "token_id": entry.token_id,
                        "project_id": entry.project_id,
                        "allow": entry.allow_self_approval,
                        "user_id": entry.user_id,
                    },
                )
        except IntegrityError as exc:
            raise _constraint_failure(exc, "invalid audit entry") from None
        return entry

    async def list(self, tenant_id: str, limit: int = 50) -> list[AuthAuditEntry]:
        if type(limit) is not int or not 1 <= limit <= AUDIT_LIMIT_MAX:
            raise ValueError("invalid page")
        tenant = _uuid(tenant_id)
        if tenant is None:
            return []
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_AUDIT_COLUMNS} FROM auth_audit WHERE tenant_id = CAST(:t AS uuid) "
                            "ORDER BY at DESC, CAST(id AS text) DESC LIMIT :limit"
                        ),
                        {"t": tenant, "limit": limit},
                    )
                )
                .mappings()
                .all()
            )
        return [
            AuthAuditEntry(
                id=str(row["id"]),
                tenant_id=str(row["tenant_id"]),
                action=row["action"],
                actor=row["actor"],
                at=row["at"],
                token_id=_opt(row["token_id"]),
                project_id=_opt(row["project_id"]),
                allow_self_approval=row["allow_self_approval"],
                user_id=_opt(row["user_id"]),
            )
            for row in rows
        ]


class SqlProjectAuthPolicyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, scope: Scope) -> ProjectAuthPolicy | None:
        tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
        if tenant is None or project is None:
            return None
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(
                            "SELECT allow_self_approval, updated_by, updated_at FROM project_auth_policies "
                            "WHERE tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid)"
                        ),
                        {"t": tenant, "p": project},
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        return ProjectAuthPolicy(
            allow_self_approval=row["allow_self_approval"], updated_by=row["updated_by"], updated_at=row["updated_at"]
        )

    async def set(self, scope: Scope, allow: bool, actor: str, now: datetime) -> ProjectAuthPolicy:
        policy = ProjectAuthPolicy(allow_self_approval=allow, updated_by=actor, updated_at=now)
        tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
        if tenant is None or project is None:
            raise ValueError("invalid scope")
        try:
            async with write(self._session) as session:
                await session.execute(
                    text(
                        "INSERT INTO project_auth_policies (tenant_id, project_id, allow_self_approval, updated_by, "
                        "updated_at) VALUES (CAST(:t AS uuid), CAST(:p AS uuid), :allow, :actor, :now) "
                        "ON CONFLICT (tenant_id, project_id) DO UPDATE SET "
                        "allow_self_approval = EXCLUDED.allow_self_approval, "
                        "updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at"
                    ),
                    {"t": tenant, "p": project, "allow": allow, "actor": actor, "now": now},
                )
        except IntegrityError as exc:
            raise _constraint_failure(exc, "invalid policy") from None
        return policy
