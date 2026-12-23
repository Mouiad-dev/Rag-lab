# ruff: noqa: E501
"""SQL auth repositories: shared contract checks, database guards, digest-only storage, migration 0021."""

import asyncio
import functools
import os
import sys

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain.auth_testing import AUTH_REPOSITORY_CHECKS, AuthRepos, make_token
    from rag_foundry_domain.uow_adapters import PerCall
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


class _Factory:
    def __init__(self):
        self.databases = []

    def database(self):
        db = create_database(_url())
        self.databases.append(db)
        return db

    async def __call__(self):
        db = self.database()
        return AuthRepos(PerCall(db.uow, "tokens"), PerCall(db.uow, "auth_audit"), PerCall(db.uow, "auth_policies"))

    async def close(self):
        for db in self.databases:
            await db.dispose()


@pytest.mark.parametrize(
    "check", AUTH_REPOSITORY_CHECKS if _URL else [None], ids=lambda c: getattr(c, "__name__", "none")
)
@run
async def test_auth_repository_check(check):
    factory = _Factory()
    try:
        await check(factory)
    finally:
        await factory.close()


@run
async def test_database_guards_digest_only_and_migration_roundtrip():
    factory = _Factory()
    try:
        repos = await factory()
        token = await repos.tokens.create(make_token())

        async def rejected(sql, params, message):
            with pytest.raises(DBAPIError, match=message):
                async with factory.database().sessionmaker() as session, session.begin():
                    await session.execute(text(sql), params)

        insert = (
            "INSERT INTO api_tokens (id, public_id, sha256, tenant_id, project_ids, actor_id, role, created_by, "
            "created_at, expires_at) VALUES (gen_random_uuid(), :public_id, :sha, gen_random_uuid(), "
            "CAST(:projects AS uuid[]), :actor, :role, 'admin', now(), now() + interval '1 day')"
        )
        fresh = make_token()
        base = {
            "public_id": fresh.public_id,
            "sha": fresh.sha256,
            "projects": "{" + fresh.project_ids[0] + "}",
            "actor": "alice",
            "role": "member",
        }
        await rejected(insert, {**base, "projects": "{}"}, "ck_api_tokens_projects")
        await rejected(insert, {**base, "role": "owner"}, "ck_api_tokens_role")
        await rejected(insert, {**base, "actor": "local-dev"}, "ck_api_tokens_actor")
        await rejected(insert, {**base, "actor": "a" * 129}, "value too long|ck_api_tokens_actor")
        await rejected(insert, {**base, "sha": "A" * 64}, "ck_api_tokens_sha")
        await rejected(insert, {**base, "sha": token.sha256}, "uq_api_tokens_sha256")
        await rejected(insert, {**base, "public_id": token.public_id}, "uq_api_tokens_public_id")
        await rejected(
            "UPDATE api_tokens SET revoked_at = now() WHERE sha256 = :sha",
            {"sha": token.sha256},
            "ck_api_tokens_revoked",
        )
        # the table holds digests only: no column can carry a raw token
        async with factory.databases[0].engine.connect() as connection:
            columns = {
                row[0]
                for row in await connection.execute(
                    text("SELECT column_name FROM information_schema.columns WHERE table_name = 'api_tokens'")
                )
            }
        assert "sha256" in columns and not {"token", "secret", "raw_token"} & columns
        # Alembic runs its own event loop, so it must not run on this test's loop.
        await asyncio.to_thread(run_migrations, _url(), "downgrade", "0020_experiment_runs")
        async with factory.databases[0].engine.connect() as connection:
            for table in ("api_tokens", "auth_audit", "project_auth_policies"):
                assert await connection.scalar(text(f"SELECT to_regclass('{table}') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('experiment_runs') IS NOT NULL"))
        await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
        async with factory.databases[0].engine.connect() as connection:
            for table in ("api_tokens", "auth_audit", "project_auth_policies"):
                assert await connection.scalar(text(f"SELECT to_regclass('{table}') IS NOT NULL"))
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == "0028_index_planned_chunks"
            )
    finally:
        await factory.close()
