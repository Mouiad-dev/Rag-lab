"""SQL user and refresh-token repositories (ADR-0033)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.run_events import require_utc
from rag_foundry_domain.users import RefreshToken, User, normalize_username
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write
from rag_foundry_storage.sql.auth_repository import _constraint_failure, _uuid

_USER_COLUMNS = """id, tenant_id, username, display_name, password_hash, role, project_ids, disabled,
    must_change_password, created_by, created_at, password_changed_at, last_login_at"""
_REFRESH_COLUMNS = "id, family_id, tenant_id, user_id, sha256, persistent, created_at, expires_at, used_at, revoked_at"


def _user(row: Any) -> User:
    return User(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        username=row["username"],
        display_name=row["display_name"],
        password_hash=row["password_hash"],
        role=row["role"],
        project_ids=tuple(str(project_id) for project_id in row["project_ids"]),
        disabled=row["disabled"],
        must_change_password=row["must_change_password"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        password_changed_at=row["password_changed_at"],
        last_login_at=row["last_login_at"],
    )


def _refresh_token(row: Any) -> RefreshToken:
    return RefreshToken(
        id=str(row["id"]),
        family_id=str(row["family_id"]),
        tenant_id=str(row["tenant_id"]),
        user_id=str(row["user_id"]),
        sha256=row["sha256"],
        persistent=row["persistent"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        used_at=row["used_at"],
        revoked_at=row["revoked_at"],
    )


class SqlUserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, user: User) -> User:
        try:
            async with write(self._session) as session:
                await session.execute(
                    text(f"""INSERT INTO users ({_USER_COLUMNS}) VALUES (
                        CAST(:id AS uuid), CAST(:t AS uuid), :username, :display_name, :password_hash, :role,
                        :projects, :disabled, :must_change, :created_by, :created_at, :password_changed_at,
                        :last_login_at
                    )"""),
                    {
                        "id": user.id,
                        "t": user.tenant_id,
                        "username": user.username,
                        "display_name": user.display_name,
                        "password_hash": user.password_hash,
                        "role": user.role,
                        "projects": [uuid.UUID(project_id) for project_id in user.project_ids],
                        "disabled": user.disabled,
                        "must_change": user.must_change_password,
                        "created_by": user.created_by,
                        "created_at": user.created_at,
                        "password_changed_at": user.password_changed_at,
                        "last_login_at": user.last_login_at,
                    },
                )
        except IntegrityError as exc:
            raise _constraint_failure(exc, "invalid user") from None
        return user

    async def find_by_username(self, username: str) -> User | None:
        try:
            normalized = normalize_username(username)
        except ValueError:
            return None
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(f"SELECT {_USER_COLUMNS} FROM users WHERE username = :username"),
                        {"username": normalized},
                    )
                )
                .mappings()
                .one_or_none()
            )
        return None if row is None else _user(row)

    async def _fetch(self, session: AsyncSession, tenant_id: str, user_id: str, *, lock: bool = False) -> User:
        tenant, uid = _uuid(tenant_id), _uuid(user_id)
        if tenant is None or uid is None:
            raise NotFoundError()
        row = (
            (
                await session.execute(
                    text(
                        f"SELECT {_USER_COLUMNS} FROM users WHERE tenant_id = CAST(:t AS uuid) "
                        "AND id = CAST(:id AS uuid)" + (" FOR UPDATE" if lock else "")
                    ),
                    {"t": tenant, "id": uid},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise NotFoundError()
        return _user(row)

    async def get(self, tenant_id: str, user_id: str) -> User:
        async with read(self._session) as session:
            return await self._fetch(session, tenant_id, user_id)

    async def list(self, tenant_id: str) -> list[User]:
        tenant = _uuid(tenant_id)
        if tenant is None:
            return []
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_USER_COLUMNS} FROM users WHERE tenant_id = CAST(:t AS uuid) "
                            "ORDER BY created_at, id"
                        ),
                        {"t": tenant},
                    )
                )
                .mappings()
                .all()
            )
        return [_user(row) for row in rows]

    async def _update(self, tenant_id: str, user_id: str, assignments: str, params: dict[str, object]) -> User:
        async with write(self._session) as session:
            current = await self._fetch(session, tenant_id, user_id, lock=True)
            await session.execute(
                text(f"UPDATE users SET {assignments} WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:id AS uuid)"),
                {**params, "t": current.tenant_id, "id": current.id},
            )
            return await self._fetch(session, tenant_id, user_id)

    async def set_password(
        self, tenant_id: str, user_id: str, password_hash: str, must_change: bool, now: datetime
    ) -> User:
        require_utc(now)
        try:
            return await self._update(
                tenant_id,
                user_id,
                "password_hash = :hash, must_change_password = :must_change, password_changed_at = :now",
                {"hash": password_hash, "must_change": must_change, "now": now},
            )
        except IntegrityError as exc:
            raise _constraint_failure(exc, "invalid user") from None

    async def replace_hash(self, tenant_id: str, user_id: str, password_hash: str) -> User:
        try:
            return await self._update(tenant_id, user_id, "password_hash = :hash", {"hash": password_hash})
        except IntegrityError as exc:
            raise _constraint_failure(exc, "invalid user") from None

    async def set_disabled(self, tenant_id: str, user_id: str, disabled: bool) -> User:
        return await self._update(tenant_id, user_id, "disabled = :disabled", {"disabled": disabled})

    async def update_profile(
        self, tenant_id: str, user_id: str, display_name: str, role: str, project_ids: tuple[str, ...]
    ) -> User:
        try:
            return await self._update(
                tenant_id,
                user_id,
                "display_name = :display_name, role = :role, project_ids = :projects",
                {"display_name": display_name, "role": role, "projects": [uuid.UUID(p) for p in project_ids]},
            )
        except IntegrityError as exc:
            raise _constraint_failure(exc, "invalid user") from None

    async def record_login(self, tenant_id: str, user_id: str, now: datetime) -> User:
        require_utc(now)
        return await self._update(tenant_id, user_id, "last_login_at = :now", {"now": now})


class SqlRefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, token: RefreshToken) -> RefreshToken:
        if token.used_at is not None or token.revoked_at is not None:
            raise ValueError("new refresh token must be active")
        try:
            async with write(self._session) as session:
                await session.execute(
                    text(f"""INSERT INTO refresh_tokens ({_REFRESH_COLUMNS}) VALUES (
                        CAST(:id AS uuid), CAST(:family AS uuid), CAST(:t AS uuid), CAST(:user AS uuid), :sha,
                        :persistent, :created_at, :expires_at, NULL, NULL
                    )"""),
                    {
                        "id": token.id,
                        "family": token.family_id,
                        "t": token.tenant_id,
                        "user": token.user_id,
                        "sha": token.sha256,
                        "persistent": token.persistent,
                        "created_at": token.created_at,
                        "expires_at": token.expires_at,
                    },
                )
        except IntegrityError as exc:
            raise _constraint_failure(exc, "invalid refresh token") from None
        return token

    async def find_by_digest(self, sha256: str) -> RefreshToken | None:
        if not isinstance(sha256, str) or len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            return None
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(f"SELECT {_REFRESH_COLUMNS} FROM refresh_tokens WHERE sha256 = :sha"), {"sha": sha256}
                    )
                )
                .mappings()
                .one_or_none()
            )
        return None if row is None else _refresh_token(row)

    async def mark_used(self, tenant_id: str, token_id: str, now: datetime) -> bool:
        require_utc(now)
        tenant, tid = _uuid(tenant_id), _uuid(token_id)
        if tenant is None or tid is None:
            return False
        async with write(self._session) as session:
            result = await session.execute(
                text("""UPDATE refresh_tokens SET used_at = :now
                    WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:id AS uuid)
                      AND used_at IS NULL AND revoked_at IS NULL RETURNING id"""),
                {"now": now, "t": tenant, "id": tid},
            )
            return result.scalar_one_or_none() is not None

    async def revoke_family(self, tenant_id: str, family_id: str, now: datetime) -> int:
        require_utc(now)
        tenant, family = _uuid(tenant_id), _uuid(family_id)
        if tenant is None or family is None:
            return 0
        async with write(self._session) as session:
            result = await session.execute(
                text("""UPDATE refresh_tokens SET revoked_at = :now
                    WHERE tenant_id = CAST(:t AS uuid) AND family_id = CAST(:family AS uuid)
                      AND revoked_at IS NULL"""),
                {"now": now, "t": tenant, "family": family},
            )
            return result.rowcount

    async def revoke_user(self, tenant_id: str, user_id: str, now: datetime, keep_family: str | None = None) -> int:
        require_utc(now)
        tenant, uid = _uuid(tenant_id), _uuid(user_id)
        family = None if keep_family is None else _uuid(keep_family)
        if tenant is None or uid is None or (keep_family is not None and family is None):
            return 0
        async with write(self._session) as session:
            result = await session.execute(
                text("""UPDATE refresh_tokens SET revoked_at = :now
                    WHERE tenant_id = CAST(:t AS uuid) AND user_id = CAST(:user AS uuid)
                      AND (CAST(:keep_family AS uuid) IS NULL OR family_id <> CAST(:keep_family AS uuid))
                      AND revoked_at IS NULL"""),
                {"now": now, "t": tenant, "user": uid, "keep_family": family},
            )
            return result.rowcount

    async def family_active(self, tenant_id: str, family_id: str, now: datetime) -> bool:
        require_utc(now)
        tenant, family = _uuid(tenant_id), _uuid(family_id)
        if tenant is None or family is None:
            return False
        async with read(self._session) as session:
            return bool(
                await session.scalar(
                    text("""SELECT EXISTS (SELECT 1 FROM refresh_tokens
                        WHERE tenant_id = CAST(:t AS uuid) AND family_id = CAST(:family AS uuid)
                          AND revoked_at IS NULL AND expires_at > :now)"""),
                    {"t": tenant, "family": family, "now": now},
                )
            )
