"""Tenant-scoped users and refresh-token families for username/password sessions."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from rag_foundry_domain.auth import RESERVED_ACTOR, ROLES, check_actor, check_uuid4, is_sha256_digest
from rag_foundry_domain.run_events import require_utc

USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}")
_MIN_UTC = datetime.min.replace(tzinfo=UTC)


def normalize_username(raw: str) -> str:
    """Normalize the global login name; collisions are intentionally global across tenants.

    A username_taken answer therefore shows that a name exists in some tenant; accepted (ADR-0033 D1, open item).
    """
    if not isinstance(raw, str) or not raw.isascii():
        # ASCII only, so lookalikes such as the Kelvin sign never fold into an ASCII name.
        raise ValueError("invalid username")
    username = raw.strip().lower()
    if USERNAME_RE.fullmatch(username) is None or check_actor(username) == RESERVED_ACTOR:
        raise ValueError("invalid username")
    return username


@dataclass(frozen=True)
class User:
    id: str
    tenant_id: str
    username: str
    display_name: str
    password_hash: str = field(repr=False)
    role: str = "member"
    project_ids: tuple[str, ...] = ()
    disabled: bool = False
    must_change_password: bool = False
    created_by: str = "local-dev"
    created_at: datetime = _MIN_UTC
    password_changed_at: datetime = _MIN_UTC
    last_login_at: datetime | None = None

    def __post_init__(self) -> None:
        check_uuid4(self.id)
        check_uuid4(self.tenant_id)
        if normalize_username(self.username) != self.username:
            raise ValueError("invalid username")
        if not isinstance(self.display_name, str) or not 1 <= len(self.display_name) <= 80:
            raise ValueError("invalid display name")
        if any(unicodedata.category(char) == "Cc" for char in self.display_name):
            raise ValueError("invalid display name")
        if not isinstance(self.password_hash, str) or not self.password_hash.startswith("$argon2id$"):
            raise ValueError("invalid password hash")
        if self.role not in ROLES:
            raise ValueError("invalid user role")
        if not isinstance(self.project_ids, tuple) or not self.project_ids:
            raise ValueError("invalid user projects")
        for project_id in self.project_ids:
            check_uuid4(project_id)
        if len(set(self.project_ids)) != len(self.project_ids):
            raise ValueError("invalid user projects")
        if type(self.disabled) is not bool or type(self.must_change_password) is not bool:
            raise ValueError("invalid user flags")
        check_actor(self.created_by)
        for value in (self.created_at, self.password_changed_at):
            require_utc(value)
        if self.password_changed_at.microsecond:
            raise ValueError("password change time must have second precision")
        if self.last_login_at is not None:
            require_utc(self.last_login_at)


@dataclass(frozen=True)
class RefreshToken:
    id: str
    family_id: str
    tenant_id: str
    user_id: str
    sha256: str = field(repr=False)
    persistent: bool = False
    created_at: datetime = _MIN_UTC
    expires_at: datetime = _MIN_UTC
    used_at: datetime | None = None
    revoked_at: datetime | None = None

    def __post_init__(self) -> None:
        for value in (self.id, self.family_id, self.tenant_id, self.user_id):
            check_uuid4(value)
        if not is_sha256_digest(self.sha256):
            raise ValueError("invalid refresh token digest")
        if type(self.persistent) is not bool:
            raise ValueError("invalid persistence flag")
        require_utc(self.created_at)
        require_utc(self.expires_at)
        if self.expires_at <= self.created_at:
            raise ValueError("invalid refresh token expiry")
        if self.used_at is not None:
            require_utc(self.used_at)
        if self.revoked_at is not None:
            require_utc(self.revoked_at)


@runtime_checkable
class UserRepository(Protocol):
    async def create(self, user: User) -> User: ...
    async def find_by_username(self, username: str) -> User | None:
        """The only unscoped read: for login, the actor collision checks, the password change and admin user creation.

        The password change looks up the signed-in actor by name; the caller must check the tenant.
        Admin user creation checks a global name clash; token creation checks it against its own tenant.

        A malformed username returns None (never raises), so login can answer with the same
        generic error as for an unknown user.
        """
        ...

    async def get(self, tenant_id: str, user_id: str) -> User: ...
    async def list(self, tenant_id: str) -> list[User]: ...
    async def set_password(
        self, tenant_id: str, user_id: str, password_hash: str, must_change: bool, now: datetime
    ) -> User: ...
    async def replace_hash(self, tenant_id: str, user_id: str, password_hash: str) -> User: ...
    async def set_disabled(self, tenant_id: str, user_id: str, disabled: bool) -> User: ...
    async def update_profile(
        self, tenant_id: str, user_id: str, display_name: str, role: str, project_ids: tuple[str, ...]
    ) -> User: ...
    async def record_login(self, tenant_id: str, user_id: str, now: datetime) -> User: ...


@runtime_checkable
class RefreshTokenRepository(Protocol):
    async def create(self, token: RefreshToken) -> RefreshToken: ...
    async def find_by_digest(self, sha256: str) -> RefreshToken | None: ...
    async def mark_used(self, tenant_id: str, token_id: str, now: datetime) -> bool: ...
    async def revoke_family(self, tenant_id: str, family_id: str, now: datetime) -> int: ...
    async def revoke_user(self, tenant_id: str, user_id: str, now: datetime, keep_family: str | None = None) -> int: ...
    async def family_active(self, tenant_id: str, family_id: str, now: datetime) -> bool: ...
