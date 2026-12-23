"""In-memory auth repositories and the shared contract checks the SQL repositories reuse.

Tokens here are random digests built at runtime; no raw token and no fixed secret appears in this module.
"""

from __future__ import annotations

import dataclasses
import hashlib
import secrets
import string
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from rag_foundry_domain.auth import (
    AUDIT_LIMIT_MAX,
    ApiToken,
    ApiTokenRepository,
    AuthAuditEntry,
    AuthAuditRepository,
    ProjectAuthPolicy,
    ProjectAuthPolicyRepository,
    check_actor,
    is_sha256_digest,
)
from rag_foundry_domain.documents import Scope, new_id
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.run_events import require_utc

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
NAIVE = datetime(2026, 1, 1, 12, 0)
_B32 = string.ascii_lowercase + "234567"  # base32 alphabet


class InMemoryApiTokenRepository:
    def __init__(self) -> None:
        self._rows: dict[str, ApiToken] = {}

    def _find(self, tenant_id: str, token_id: str) -> ApiToken:
        row = self._rows.get(token_id) if isinstance(token_id, str) else None
        if row is None or row.tenant_id != tenant_id:
            raise NotFoundError()
        return row

    async def create(self, token: ApiToken) -> ApiToken:
        if token.revoked_at is not None:
            raise ValueError("new token must not be revoked")
        for row in self._rows.values():
            if token.id == row.id or token.sha256 == row.sha256 or token.public_id == row.public_id:
                raise ValueError("invalid api token")
        self._rows[token.id] = token
        return token

    async def find_by_digest(self, sha256: str) -> ApiToken | None:
        if not is_sha256_digest(sha256):
            return None
        return next((row for row in self._rows.values() if row.sha256 == sha256), None)

    async def actor_exists(self, tenant_id: str, actor_id: str) -> bool:
        return any(row.tenant_id == tenant_id and row.actor_id == actor_id for row in self._rows.values())

    async def get(self, tenant_id: str, token_id: str) -> ApiToken:
        return self._find(tenant_id, token_id)

    async def list(self, tenant_id: str) -> list[ApiToken]:
        rows = [row for row in self._rows.values() if row.tenant_id == tenant_id]
        rows.sort(key=lambda row: (row.created_at, row.id), reverse=True)
        return rows

    async def revoke(self, tenant_id: str, token_id: str, actor: str, now: datetime) -> ApiToken:
        require_utc(now)
        check_actor(actor)
        row = self._find(tenant_id, token_id)
        if row.revoked_at is not None:
            return row
        updated = dataclasses.replace(row, revoked_at=now, revoked_by=actor)
        self._rows[token_id] = updated
        return updated


class InMemoryAuthAuditRepository:
    def __init__(self) -> None:
        self._rows: dict[str, AuthAuditEntry] = {}

    async def append(self, entry: AuthAuditEntry) -> AuthAuditEntry:
        if entry.id in self._rows:
            raise ValueError("duplicate audit id")
        self._rows[entry.id] = entry
        return entry

    async def list(self, tenant_id: str, limit: int = 50) -> list[AuthAuditEntry]:
        if type(limit) is not int or not 1 <= limit <= AUDIT_LIMIT_MAX:
            raise ValueError("invalid page")
        rows = [row for row in self._rows.values() if row.tenant_id == tenant_id]
        rows.sort(key=lambda row: (row.at, row.id), reverse=True)
        return rows[:limit]


class InMemoryProjectAuthPolicyRepository:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], ProjectAuthPolicy] = {}

    async def get(self, scope: Scope) -> ProjectAuthPolicy | None:
        return self._rows.get((scope.tenant_id, scope.project_id))

    async def set(self, scope: Scope, allow: bool, actor: str, now: datetime) -> ProjectAuthPolicy:
        policy = ProjectAuthPolicy(allow_self_approval=allow, updated_by=actor, updated_at=now)
        self._rows[(scope.tenant_id, scope.project_id)] = policy
        return policy


@dataclass(frozen=True)
class AuthRepos:
    tokens: ApiTokenRepository
    audit: AuthAuditRepository
    policies: ProjectAuthPolicyRepository


class AuthReposFactory(Protocol):
    def __call__(self) -> Awaitable[AuthRepos]: ...


def in_memory_auth_repos() -> AuthRepos:
    return AuthRepos(InMemoryApiTokenRepository(), InMemoryAuthAuditRepository(), InMemoryProjectAuthPolicyRepository())


def make_token(
    tenant_id: str | None = None,
    *,
    project_ids: tuple[str, ...] | None = None,
    role: str = "member",
    actor_id: str = "alice",
    created_at: datetime = NOW,
    ttl: timedelta = timedelta(days=90),
) -> ApiToken:
    """A token row with a runtime-random digest and public id (the raw token never exists here)."""
    return ApiToken(
        id=new_id(),
        public_id="".join(secrets.choice(_B32) for _ in range(8)),
        sha256=hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
        tenant_id=tenant_id or new_id(),
        project_ids=project_ids or (new_id(),),
        actor_id=actor_id,
        role=role,
        created_by="admin",
        created_at=created_at,
        expires_at=created_at + ttl,
    )


async def _raises(awaitable: Awaitable[object], expected: type[Exception]) -> Exception:
    try:
        await awaitable
    except expected as error:
        return error
    raise AssertionError(f"{expected.__name__} not raised")


async def check_token_tenant_isolation(factory: AuthReposFactory) -> None:
    repos = await factory()
    tenant, other = new_id(), new_id()
    token = await repos.tokens.create(make_token(tenant))
    unknown = await _raises(repos.tokens.get(tenant, new_id()), NotFoundError)
    foreign = await _raises(repos.tokens.get(other, token.id), NotFoundError)
    assert str(foreign) == str(unknown)
    await _raises(repos.tokens.revoke(other, token.id, "eve", NOW), NotFoundError)
    await _raises(repos.tokens.revoke(tenant, new_id(), "eve", NOW), NotFoundError)
    assert await repos.tokens.list(other) == []
    assert await repos.tokens.list(tenant) == [token]
    stored = await repos.tokens.get(tenant, token.id)
    assert stored == token and stored.revoked_at is None


async def check_token_uniqueness(factory: AuthReposFactory) -> None:
    repos = await factory()
    tenant = new_id()
    first = await repos.tokens.create(make_token(tenant))
    other = make_token(tenant)
    await _raises(repos.tokens.create(dataclasses.replace(other, sha256=first.sha256)), ValueError)
    await _raises(repos.tokens.create(dataclasses.replace(other, public_id=first.public_id)), ValueError)
    await _raises(repos.tokens.create(dataclasses.replace(other, id=first.id)), ValueError)
    # uniqueness holds across tenants too
    foreign = make_token()
    await _raises(repos.tokens.create(dataclasses.replace(foreign, sha256=first.sha256)), ValueError)
    assert await repos.tokens.list(tenant) == [first]
    assert await repos.tokens.list(foreign.tenant_id) == []
    await repos.tokens.create(other)
    assert {t.id for t in await repos.tokens.list(tenant)} == {first.id, other.id}
    revoked = dataclasses.replace(make_token(tenant), revoked_at=NOW, revoked_by="admin")
    await _raises(repos.tokens.create(revoked), ValueError)


async def check_token_revoke_idempotent(factory: AuthReposFactory) -> None:
    repos = await factory()
    tenant = new_id()
    token = await repos.tokens.create(make_token(tenant))
    later = NOW + timedelta(minutes=5)
    first = await repos.tokens.revoke(tenant, token.id, "admin", NOW)
    assert (first.revoked_at, first.revoked_by) == (NOW, "admin")
    assert dataclasses.replace(first, revoked_at=None, revoked_by=None) == token
    second = await repos.tokens.revoke(tenant, token.id, "someone-else", later)
    assert second == first
    assert await repos.tokens.get(tenant, token.id) == first
    assert await repos.tokens.list(tenant) == [first]
    await _raises(repos.tokens.revoke(tenant, token.id, "Bad Actor", later), ValueError)


async def check_find_by_digest(factory: AuthReposFactory) -> None:
    repos = await factory()
    tenant = new_id()
    live = await repos.tokens.create(make_token(tenant))
    expired = await repos.tokens.create(make_token(tenant, created_at=NOW - timedelta(days=100)))
    gone = await repos.tokens.create(make_token(tenant))
    revoked = await repos.tokens.revoke(tenant, gone.id, "admin", NOW)
    assert await repos.tokens.find_by_digest(live.sha256) == live
    assert await repos.tokens.find_by_digest(expired.sha256) == expired
    found = await repos.tokens.find_by_digest(gone.sha256)
    assert found == revoked and found is not None and found.revoked_at == NOW
    assert await repos.tokens.find_by_digest(hashlib.sha256(secrets.token_bytes(16)).hexdigest()) is None
    for bad in ("", "x" * 64, live.sha256.upper(), live.sha256[:-1]):
        assert await repos.tokens.find_by_digest(bad) is None


async def check_actor_exists_is_tenant_scoped(factory: AuthReposFactory) -> None:
    repos = await factory()
    tenant, other = new_id(), new_id()
    token = await repos.tokens.create(make_token(tenant, actor_id="alice"))
    assert await repos.tokens.actor_exists(tenant, "alice") is True
    assert await repos.tokens.actor_exists(other, "alice") is False
    assert await repos.tokens.actor_exists(tenant, "bob") is False
    await repos.tokens.revoke(tenant, token.id, "admin", NOW)
    assert await repos.tokens.actor_exists(tenant, "alice") is True


async def check_policy_defaults_to_refuse(factory: AuthReposFactory) -> None:
    repos = await factory()
    scope = Scope(tenant_id=new_id(), project_id=new_id())
    other_project = Scope(tenant_id=scope.tenant_id, project_id=new_id())
    other_tenant = Scope(tenant_id=new_id(), project_id=scope.project_id)
    assert await repos.policies.get(scope) is None
    allowed = await repos.policies.set(scope, True, "admin", NOW)
    assert (allowed.allow_self_approval, allowed.updated_by, allowed.updated_at) == (True, "admin", NOW)
    assert await repos.policies.get(scope) == allowed
    assert await repos.policies.get(other_project) is None
    assert await repos.policies.get(other_tenant) is None
    later = NOW + timedelta(minutes=1)
    refused = await repos.policies.set(scope, False, "admin2", later)
    assert await repos.policies.get(scope) == refused
    assert refused.allow_self_approval is False and refused.updated_at == later
    await _raises(repos.policies.set(scope, True, "admin", NAIVE), ValueError)
    await _raises(repos.policies.set(scope, True, "Bad Actor", later), ValueError)
    assert await repos.policies.get(scope) == refused


async def check_naive_datetimes_rejected(factory: AuthReposFactory) -> None:
    repos = await factory()
    tenant = new_id()
    good = make_token(tenant)
    for field_name in ("created_at", "expires_at"):
        with_naive = {field_name: NAIVE}
        try:
            dataclasses.replace(good, **with_naive)
        except ValueError:
            pass
        else:
            raise AssertionError(f"naive {field_name} accepted")
    try:
        AuthAuditEntry(id=new_id(), tenant_id=tenant, action="bootstrap", actor="admin", at=NAIVE)
    except ValueError:
        pass
    else:
        raise AssertionError("naive audit time accepted")
    token = await repos.tokens.create(good)
    await _raises(repos.tokens.revoke(tenant, token.id, "admin", NAIVE), ValueError)
    assert (await repos.tokens.get(tenant, token.id)).revoked_at is None


async def check_audit_log(factory: AuthReposFactory) -> None:
    repos = await factory()
    tenant, other = new_id(), new_id()
    token_id, project_id = new_id(), new_id()
    entries = [
        AuthAuditEntry(new_id(), tenant, "bootstrap", "admin", NOW),
        AuthAuditEntry(new_id(), tenant, "token_created", "admin", NOW + timedelta(minutes=1), token_id=token_id),
        AuthAuditEntry(new_id(), tenant, "token_revoked", "admin", NOW + timedelta(minutes=2), token_id=token_id),
        AuthAuditEntry(
            new_id(),
            tenant,
            "self_approval_policy_set",
            "admin",
            NOW + timedelta(minutes=3),
            project_id=project_id,
            allow_self_approval=True,
        ),
    ]
    for entry in entries:
        assert await repos.audit.append(entry) == entry
    await _raises(repos.audit.append(entries[0]), ValueError)
    await repos.audit.append(AuthAuditEntry(new_id(), other, "bootstrap", "root", NOW))
    assert await repos.audit.list(tenant) == list(reversed(entries))
    assert await repos.audit.list(tenant, 2) == [entries[3], entries[2]]
    assert [e.actor for e in await repos.audit.list(other)] == ["root"]
    assert await repos.audit.list(new_id()) == []
    for limit in (0, AUDIT_LIMIT_MAX + 1):
        await _raises(repos.audit.list(tenant, limit), ValueError)
    for bad in (
        {"action": "token_created"},
        {"action": "self_approval_policy_set", "project_id": project_id},
        {"action": "login"},
        {"action": "bootstrap", "allow_self_approval": True},
    ):
        fields = {"id": new_id(), "tenant_id": tenant, "actor": "admin", "at": NOW, **bad}
        try:
            AuthAuditEntry(**fields)
        except ValueError:
            continue
        raise AssertionError("invalid audit entry accepted")


AUTH_REPOSITORY_CHECKS = (
    check_token_tenant_isolation,
    check_token_uniqueness,
    check_token_revoke_idempotent,
    check_find_by_digest,
    check_actor_exists_is_tenant_scoped,
    check_policy_defaults_to_refuse,
    check_naive_datetimes_rejected,
    check_audit_log,
)
