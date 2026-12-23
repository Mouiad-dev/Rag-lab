# ruff: noqa: E501
"""SQL user and refresh-token repositories: contracts, concurrency and migration 0024."""

import asyncio
import dataclasses
import functools
import os
import sys
import uuid

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain.errors import NotFoundError
    from rag_foundry_domain.uow_adapters import PerCall
    from rag_foundry_domain.users_testing import USER_REPOSITORY_CHECKS, UserRepos, make_refresh, make_user
    from rag_foundry_storage.sql.database import create_database
    from rag_foundry_storage.sql.migrate import run_migrations
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError


def run(coro_fn):
    @functools.wraps(coro_fn)
    def wrapper(*args, **kwargs):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            return runner.run(coro_fn(*args, **kwargs))

    return wrapper


def _url():
    assert _URL
    return SecretStr(_URL)


@pytest.fixture(scope="module", autouse=True)
def migrated():
    run_migrations(_url(), "upgrade", "head")


class _RefreshWithUser:
    def __init__(self, users, refresh):
        self._users, self._refresh = users, refresh

    def __getattr__(self, name):
        method = getattr(self._refresh, name)
        if name != "create":
            return method

        async def create(token):
            try:
                await self._users.get(token.tenant_id, token.user_id)
            except NotFoundError:
                uname = "u" + token.user_id.replace("-", "")[:12]
                await self._users.create(
                    dataclasses.replace(make_user(token.tenant_id, username=uname), id=token.user_id)
                )
            return await method(token)

        return create


class _Factory:
    def __init__(self):
        self.databases = []

    def database(self):
        db = create_database(_url())
        self.databases.append(db)
        return db

    async def __call__(self):
        db = self.database()
        async with db.sessionmaker() as session, session.begin():
            await session.execute(text("TRUNCATE refresh_tokens, users CASCADE"))
        users, refresh = PerCall(db.uow, "users"), PerCall(db.uow, "refresh_tokens")
        return UserRepos(users, _RefreshWithUser(users, refresh))

    async def close(self):
        for db in self.databases:
            await db.dispose()


@pytest.mark.parametrize(
    "check", USER_REPOSITORY_CHECKS if _URL else [None], ids=lambda check: getattr(check, "__name__", "none")
)
@run
async def test_user_repository_check(check):
    factory = _Factory()
    try:
        await check(factory)
    finally:
        await factory.close()


@run
async def test_mark_used_only_succeeds_once_across_sessions():
    db = create_database(_url())
    try:
        users, refresh = PerCall(db.uow, "users"), PerCall(db.uow, "refresh_tokens")
        user = await users.create(make_user(username="raceuser"))
        token = await refresh.create(make_refresh(user.tenant_id, user_id=user.id))
        first, second = await asyncio.gather(
            PerCall(db.uow, "refresh_tokens").mark_used(user.tenant_id, token.id, token.created_at),
            PerCall(db.uow, "refresh_tokens").mark_used(user.tenant_id, token.id, token.created_at),
        )
        assert sorted((first, second)) == [False, True]
    finally:
        await db.dispose()


@run
async def test_database_username_constraints_and_migration_roundtrip():
    factory = _Factory()
    try:
        repos = await factory()
        db = factory.databases[0]
        existing = await repos.users.create(make_user(username="existingname"))
        sql = """INSERT INTO users
            (id, tenant_id, username, display_name, password_hash, role, project_ids, created_by,
             created_at, password_changed_at)
            VALUES (CAST(:id AS uuid), CAST(:tenant AS uuid), :username, 'Name', '$argon2id$test',
             'member', CAST(:projects AS uuid[]), 'admin', now(), now())"""

        async def insert(username, tenant):
            async with db.sessionmaker() as session, session.begin():
                await session.execute(
                    text(sql),
                    {
                        "id": str(uuid.uuid4()),
                        "tenant": tenant,
                        "username": username,
                        "projects": "{" + existing.project_ids[0] + "}",
                    },
                )

        with pytest.raises(DBAPIError) as invalid:
            await insert("Alice", existing.tenant_id)
        assert invalid.value.orig.diag.constraint_name == "ck_users_username"
        with pytest.raises(DBAPIError) as duplicate:
            await insert(existing.username, str(uuid.uuid4()))
        assert duplicate.value.orig.diag.constraint_name == "uq_users_username"

        await asyncio.to_thread(run_migrations, _url(), "downgrade", "0023_pdf_page_sets")
        async with db.engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('users') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('refresh_tokens') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('ix_api_tokens_tenant_actor') IS NULL"))
            assert not await connection.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'auth_audit' AND column_name = 'user_id'"
                )
            )
            assert not await connection.scalar(
                text("SELECT count(*) FROM pg_constraint WHERE conname = 'ck_auth_audit_user'")
            )
        await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
        async with db.engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('users') IS NOT NULL"))
            assert await connection.scalar(text("SELECT to_regclass('refresh_tokens') IS NOT NULL"))
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == "0028_index_planned_chunks"
            )
            assert await connection.scalar(text("SELECT to_regclass('ix_api_tokens_tenant_actor') IS NOT NULL"))
            assert await connection.scalar(
                text("SELECT count(*) FROM pg_constraint WHERE conname = 'fk_refresh_tokens_user'")
            )
    finally:
        await factory.close()
