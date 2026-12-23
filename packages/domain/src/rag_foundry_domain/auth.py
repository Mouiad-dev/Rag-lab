"""API tokens (digest only), auth audit and project auth policies (ADR-0030 D2, D5, RD2).

No repository here stores or accepts a raw token. Every read except `ApiTokenRepository.find_by_digest`
is tenant scoped.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable

from rag_foundry_domain.documents import Scope
from rag_foundry_domain.run_events import require_utc

AUDIT_LIMIT_MAX = 100
ROLES = ("member", "admin")
USER_AUDIT_ACTIONS = (
    "user_created",
    "user_updated",
    "user_disabled",
    "user_enabled",
    "password_reset",
    "password_changed",
)
AUDIT_ACTIONS = ("token_created", "token_revoked", "bootstrap", "self_approval_policy_set", *USER_AUDIT_ACTIONS)
RESERVED_ACTOR = "local-dev"
_PUBLIC_ID = re.compile(r"[a-z2-7]{8}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ACTOR = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")


def is_sha256_digest(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def check_actor(value: object) -> str:
    if not isinstance(value, str) or _ACTOR.fullmatch(value) is None:
        raise ValueError("invalid actor")
    return value


def check_uuid4(value: object) -> str:
    try:
        parsed = uuid.UUID(value) if isinstance(value, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        raise ValueError("invalid id")
    return str(parsed)


@dataclass(frozen=True)
class ApiToken:
    id: str
    public_id: str
    sha256: str = field(repr=False)
    tenant_id: str
    project_ids: tuple[str, ...]
    actor_id: str
    role: str
    created_by: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None
    revoked_by: str | None = None

    def __post_init__(self) -> None:
        check_uuid4(self.id)
        check_uuid4(self.tenant_id)
        if not isinstance(self.public_id, str) or not _PUBLIC_ID.fullmatch(self.public_id):
            raise ValueError("invalid token public id")
        if not is_sha256_digest(self.sha256):
            raise ValueError("invalid token digest")
        if not isinstance(self.project_ids, tuple) or not self.project_ids:
            raise ValueError("invalid token projects")
        for project_id in self.project_ids:
            check_uuid4(project_id)
        if len(set(self.project_ids)) != len(self.project_ids):
            raise ValueError("invalid token projects")
        if check_actor(self.actor_id) == RESERVED_ACTOR:
            raise ValueError("invalid actor")
        if self.role not in ROLES:
            raise ValueError("invalid token role")
        check_actor(self.created_by)
        require_utc(self.created_at)
        require_utc(self.expires_at)
        if self.expires_at <= self.created_at:
            raise ValueError("invalid token expiry")
        if (self.revoked_at is None) != (self.revoked_by is None):
            raise ValueError("invalid token revocation")
        if self.revoked_at is not None:
            require_utc(self.revoked_at)
            check_actor(self.revoked_by)


@dataclass(frozen=True)
class AuthAuditEntry:
    id: str
    tenant_id: str
    action: str
    actor: str
    at: datetime
    token_id: str | None = None
    project_id: str | None = None
    allow_self_approval: bool | None = None
    user_id: str | None = None

    def __post_init__(self) -> None:
        check_uuid4(self.id)
        check_uuid4(self.tenant_id)
        if self.action not in AUDIT_ACTIONS:
            raise ValueError("invalid audit action")
        check_actor(self.actor)
        require_utc(self.at)
        if self.token_id is not None:
            check_uuid4(self.token_id)
        if self.project_id is not None:
            check_uuid4(self.project_id)
        if self.user_id is not None:
            check_uuid4(self.user_id)
        if self.action in ("token_created", "token_revoked") and self.token_id is None:
            raise ValueError("audit entry needs a token id")
        if (self.action == "self_approval_policy_set") != (self.allow_self_approval is not None):
            raise ValueError("invalid audit policy value")
        if self.allow_self_approval is not None and type(self.allow_self_approval) is not bool:
            raise ValueError("invalid audit policy value")
        if self.action == "self_approval_policy_set" and self.project_id is None:
            raise ValueError("audit entry needs a project id")
        if self.action in USER_AUDIT_ACTIONS and self.user_id is None:
            raise ValueError("invalid audit user id")


@dataclass(frozen=True)
class ProjectAuthPolicy:
    allow_self_approval: bool
    updated_by: str
    updated_at: datetime

    def __post_init__(self) -> None:
        if type(self.allow_self_approval) is not bool:
            raise ValueError("invalid policy value")
        check_actor(self.updated_by)
        require_utc(self.updated_at)


@runtime_checkable
class ApiTokenRepository(Protocol):
    async def create(self, token: ApiToken) -> ApiToken:
        """Store a new token row. A duplicate id, digest or public id raises ValueError."""
        ...

    async def find_by_digest(self, sha256: str) -> ApiToken | None:
        """The only unscoped read: authentication has no scope until the token is found.

        Revoked and expired rows are returned unchanged; the caller decides.
        """
        ...

    async def actor_exists(self, tenant_id: str, actor_id: str) -> bool:
        """Whether any token row in this tenant uses the actor, including revoked rows."""
        ...

    async def get(self, tenant_id: str, token_id: str) -> ApiToken:
        """Another tenant's id and an unknown id both raise the same NotFoundError."""
        ...

    async def list(self, tenant_id: str) -> list[ApiToken]: ...

    async def revoke(self, tenant_id: str, token_id: str, actor: str, now: datetime) -> ApiToken:
        """Idempotent: the row stays and the first revocation is kept."""
        ...


@runtime_checkable
class AuthAuditRepository(Protocol):
    async def append(self, entry: AuthAuditEntry) -> AuthAuditEntry: ...

    async def list(self, tenant_id: str, limit: int = 50) -> list[AuthAuditEntry]: ...


@runtime_checkable
class ProjectAuthPolicyRepository(Protocol):
    async def get(self, scope: Scope) -> ProjectAuthPolicy | None:
        """A missing policy is None and means refuse."""
        ...

    async def set(self, scope: Scope, allow: bool, actor: str, now: datetime) -> ProjectAuthPolicy: ...
