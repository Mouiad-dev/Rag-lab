"""In-memory user and refresh repositories with reusable contract checks."""

from __future__ import annotations

import dataclasses
import hashlib
import secrets
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from rag_foundry_domain.auth import AuthAuditEntry
from rag_foundry_domain.documents import new_id
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.run_events import require_utc
from rag_foundry_domain.users import RefreshToken, RefreshTokenRepository, User, UserRepository, normalize_username

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
NAIVE = datetime(2026, 1, 1, 12, 0)
_TEST_HASH = "$argon2id$v=19$m=65536,t=3,p=4$test$salt"


class InMemoryUserRepository:
    def __init__(self) -> None:
        self._rows: dict[str, User] = {}

    def _find(self, tenant_id: str, user_id: str) -> User:
        row = self._rows.get(user_id)
        if row is None or row.tenant_id != tenant_id:
            raise NotFoundError()
        return row

    async def create(self, user: User) -> User:
        if user.id in self._rows or await self.find_by_username(user.username) is not None:
            raise ValueError("duplicate user")
        self._rows[user.id] = user
        return user

    async def find_by_username(self, username: str) -> User | None:
        try:
            normalized = normalize_username(username)
        except ValueError:
            return None
        return next((row for row in self._rows.values() if row.username == normalized), None)

    async def get(self, tenant_id: str, user_id: str) -> User:
        return self._find(tenant_id, user_id)

    async def list(self, tenant_id: str) -> list[User]:
        return sorted(
            (row for row in self._rows.values() if row.tenant_id == tenant_id), key=lambda row: (row.created_at, row.id)
        )

    async def set_password(
        self, tenant_id: str, user_id: str, password_hash: str, must_change: bool, now: datetime
    ) -> User:
        require_utc(now)
        row = self._find(tenant_id, user_id)
        updated = dataclasses.replace(
            row, password_hash=password_hash, must_change_password=must_change, password_changed_at=now
        )
        self._rows[user_id] = updated
        return updated

    async def replace_hash(self, tenant_id: str, user_id: str, password_hash: str) -> User:
        row = self._find(tenant_id, user_id)
        updated = dataclasses.replace(row, password_hash=password_hash)
        self._rows[user_id] = updated
        return updated

    async def set_disabled(self, tenant_id: str, user_id: str, disabled: bool) -> User:
        row = self._find(tenant_id, user_id)
        updated = dataclasses.replace(row, disabled=disabled)
        self._rows[user_id] = updated
        return updated

    async def update_profile(
        self, tenant_id: str, user_id: str, display_name: str, role: str, project_ids: tuple[str, ...]
    ) -> User:
        row = self._find(tenant_id, user_id)
        updated = dataclasses.replace(row, display_name=display_name, role=role, project_ids=project_ids)
        self._rows[user_id] = updated
        return updated

    async def record_login(self, tenant_id: str, user_id: str, now: datetime) -> User:
        require_utc(now)
        row = self._find(tenant_id, user_id)
        updated = dataclasses.replace(row, last_login_at=now)
        self._rows[user_id] = updated
        return updated


class InMemoryRefreshTokenRepository:
    def __init__(self) -> None:
        self._rows: dict[str, RefreshToken] = {}

    async def create(self, token: RefreshToken) -> RefreshToken:
        if token.id in self._rows or any(row.sha256 == token.sha256 for row in self._rows.values()):
            raise ValueError("duplicate refresh token")
        if token.used_at is not None or token.revoked_at is not None:
            raise ValueError("new refresh token must be active")
        self._rows[token.id] = token
        return token

    async def find_by_digest(self, sha256: str) -> RefreshToken | None:
        if not isinstance(sha256, str) or len(sha256) != 64:
            return None
        return next((row for row in self._rows.values() if row.sha256 == sha256), None)

    async def mark_used(self, tenant_id: str, token_id: str, now: datetime) -> bool:
        require_utc(now)
        row = self._rows.get(token_id)
        if row is None or row.tenant_id != tenant_id or row.used_at is not None or row.revoked_at is not None:
            return False
        self._rows[token_id] = dataclasses.replace(row, used_at=now)
        return True

    async def revoke_family(self, tenant_id: str, family_id: str, now: datetime) -> int:
        require_utc(now)
        changed = 0
        for key, row in tuple(self._rows.items()):
            if row.tenant_id == tenant_id and row.family_id == family_id and row.revoked_at is None:
                self._rows[key] = dataclasses.replace(row, revoked_at=now)
                changed += 1
        return changed

    async def revoke_user(self, tenant_id: str, user_id: str, now: datetime, keep_family: str | None = None) -> int:
        require_utc(now)
        changed = 0
        for key, row in tuple(self._rows.items()):
            if (
                row.tenant_id == tenant_id
                and row.user_id == user_id
                and row.family_id != keep_family
                and row.revoked_at is None
            ):
                self._rows[key] = dataclasses.replace(row, revoked_at=now)
                changed += 1
        return changed

    async def family_active(self, tenant_id: str, family_id: str, now: datetime) -> bool:
        require_utc(now)
        return any(
            row.tenant_id == tenant_id
            and row.family_id == family_id
            and row.revoked_at is None
            and row.expires_at > now
            for row in self._rows.values()
        )


@dataclass(frozen=True)
class UserRepos:
    users: UserRepository
    refresh: RefreshTokenRepository


class UserReposFactory(Protocol):
    def __call__(self) -> Awaitable[UserRepos]: ...


def in_memory_user_repos() -> UserRepos:
    return UserRepos(InMemoryUserRepository(), InMemoryRefreshTokenRepository())


def make_user(
    tenant_id: str | None = None,
    *,
    username: str = "alice",
    display_name: str = "Alice",
    role: str = "member",
    project_ids: tuple[str, ...] | None = None,
    created_at: datetime = NOW,
) -> User:
    return User(
        new_id(),
        tenant_id or new_id(),
        normalize_username(username),
        display_name,
        _TEST_HASH,
        role,
        project_ids or (new_id(),),
        created_by="admin",
        created_at=created_at,
        password_changed_at=created_at,
    )


def make_refresh(
    tenant_id: str | None = None,
    *,
    user_id: str | None = None,
    family_id: str | None = None,
    created_at: datetime = NOW,
    ttl: timedelta = timedelta(days=7),
    persistent: bool = False,
) -> RefreshToken:
    return RefreshToken(
        new_id(),
        family_id or new_id(),
        tenant_id or new_id(),
        user_id or new_id(),
        hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
        persistent,
        created_at,
        created_at + ttl,
    )


async def _raises(awaitable: Awaitable[object], expected: type[Exception]) -> Exception:
    try:
        await awaitable
    except expected as error:
        return error
    raise AssertionError(f"{expected.__name__} not raised")


async def check_user_tenant_isolation(factory: UserReposFactory) -> None:
    repos = await factory()
    tenant, other = new_id(), new_id()
    user = await repos.users.create(make_user(tenant))
    unknown = await _raises(repos.users.get(tenant, new_id()), NotFoundError)
    foreign = await _raises(repos.users.get(other, user.id), NotFoundError)
    assert str(unknown) == str(foreign)
    assert await repos.users.list(other) == [] and await repos.users.list(tenant) == [user]
    writes = (
        repos.users.set_password(other, user.id, _TEST_HASH, True, NOW),
        repos.users.replace_hash(other, user.id, _TEST_HASH),
        repos.users.set_disabled(other, user.id, True),
        repos.users.update_profile(other, user.id, "x", "member", (new_id(),)),
        repos.users.record_login(other, user.id, NOW),
    )
    for write in writes:
        await _raises(write, NotFoundError)


async def check_username_unique(factory: UserReposFactory) -> None:
    repos = await factory()
    first = await repos.users.create(make_user(username="Alice"))
    assert first.username == "alice"
    await _raises(repos.users.create(make_user(first.tenant_id, username="alice")), ValueError)
    await _raises(repos.users.create(make_user(username="alice")), ValueError)
    assert await repos.users.find_by_username(" Alice ") == first


async def check_password_updates(factory: UserReposFactory) -> None:
    repos = await factory()
    user = await repos.users.create(make_user())
    later = NOW + timedelta(minutes=1)
    assert (
        await repos.users.replace_hash(user.tenant_id, user.id, _TEST_HASH + "x")
    ).password_changed_at == user.password_changed_at
    updated = await repos.users.set_password(user.tenant_id, user.id, _TEST_HASH, True, later)
    assert updated.password_changed_at == later and updated.must_change_password


async def check_refresh_lifecycle(factory: UserReposFactory) -> None:
    repos = await factory()
    tenant, user_id, family, other_family = new_id(), new_id(), new_id(), new_id()
    first = await repos.refresh.create(make_refresh(tenant, user_id=user_id, family_id=family))
    second = await repos.refresh.create(make_refresh(tenant, user_id=user_id, family_id=family))
    unrelated = await repos.refresh.create(make_refresh(tenant, user_id=user_id, family_id=other_family))
    assert await repos.refresh.find_by_digest(first.sha256) == first
    assert await repos.refresh.mark_used(tenant, first.id, NOW)
    assert not await repos.refresh.mark_used(tenant, first.id, NOW)
    assert await repos.refresh.revoke_family(tenant, family, NOW) == 2
    assert not await repos.refresh.mark_used(tenant, second.id, NOW)
    assert await repos.refresh.find_by_digest(second.sha256) is not None
    assert await repos.refresh.family_active(tenant, family, NOW) is False
    assert await repos.refresh.family_active(tenant, other_family, unrelated.expires_at) is False
    assert await repos.refresh.family_active(tenant, other_family, NOW) is True
    assert await repos.refresh.revoke_user(tenant, user_id, NOW, keep_family=other_family) == 0
    another = await repos.refresh.create(make_refresh(tenant, user_id=user_id))
    assert await repos.refresh.revoke_user(tenant, user_id, NOW, keep_family=other_family) == 1
    assert await repos.refresh.find_by_digest(another.sha256) is not None


async def check_invalid_models(factory: UserReposFactory) -> None:
    base = make_user()
    for changes in (
        {"username": "local-dev"},
        {"username": "ab"},
        {"created_at": NAIVE},
        {"password_changed_at": NOW.replace(microsecond=1)},
    ):
        try:
            dataclasses.replace(base, **changes)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid user accepted: {changes}")
    for username in ("local-dev", "ab"):
        try:
            normalize_username(username)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid username accepted")
    bad = make_refresh()
    try:
        dataclasses.replace(bad, created_at=NAIVE)
    except ValueError:
        pass
    else:
        raise AssertionError("naive refresh time accepted")
    repos = await factory()
    token = await repos.refresh.create(bad)
    await _raises(repos.refresh.mark_used(token.tenant_id, token.id, NAIVE), ValueError)
    try:
        AuthAuditEntry(new_id(), new_id(), "user_created", "admin", NOW)
    except ValueError:
        pass
    else:
        raise AssertionError("user audit entry without user id accepted")


USER_REPOSITORY_CHECKS = (
    check_user_tenant_isolation,
    check_username_unique,
    check_password_updates,
    check_refresh_lifecycle,
    check_invalid_models,
)
