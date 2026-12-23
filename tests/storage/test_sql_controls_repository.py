# ruff: noqa: E501
"""SQL controls repository: shared contract checks, database guards, tenant isolation, migration roundtrip."""

import asyncio
import functools
import os
import sys

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain.controls_testing import BASE_TIME, CONTROLS_REPOSITORY_CHECKS
    from rag_foundry_domain.documents import Scope
    from rag_foundry_domain.errors import NotFoundError
    from rag_foundry_domain.testing import make_scope
    from rag_foundry_domain.uow_adapters import PerCall
    from rag_foundry_storage.sql.database import create_database
    from rag_foundry_storage.sql.migrate import run_migrations
    from rag_foundry_storage.sql.uow import ensure_local_scope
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


class _EnsuringRepo:
    """Creates the tenant/project rows for any scope a shared check passes in."""

    def __init__(self, db):
        self._db, self._repo, self._seen = db, PerCall(db.uow, "controls"), set()

    def __getattr__(self, name):
        method = getattr(self._repo, name)

        async def call(*args, **kwargs):
            scope = args[0] if args and hasattr(args[0], "tenant_id") else None
            if scope is not None and (scope.tenant_id, scope.project_id) not in self._seen:
                await ensure_local_scope(self._db.uow, scope)
                self._seen.add((scope.tenant_id, scope.project_id))
            return await method(*args, **kwargs)

        return call


class _Factory:
    def __init__(self):
        self.databases = []

    def database(self):
        db = create_database(_url())
        self.databases.append(db)
        return db

    async def __call__(self):
        return _EnsuringRepo(self.database())

    async def close(self):
        for db in self.databases:
            await db.dispose()


@pytest.mark.parametrize(
    "check", CONTROLS_REPOSITORY_CHECKS if _URL else [None], ids=lambda c: getattr(c, "__name__", "none")
)
@run
async def test_controls_repository_check(check):
    # Every check uses fresh random scopes, so no table is truncated here.
    factory = _Factory()
    try:
        await check(factory)
    finally:
        await factory.close()


async def _raw_insert(db, sql: str, scope):
    async with db.sessionmaker() as session, session.begin():
        await session.execute(text(sql), {"t": scope.tenant_id, "p": scope.project_id})


@run
async def test_raw_inserts_hit_check_constraints():
    factory = _Factory()
    try:
        db, scope = factory.database(), make_scope()
        await ensure_local_scope(db.uow, scope)
        project = (
            "INSERT INTO project_controls (tenant_id, project_id, control_id, value, version, updated_by, updated_at) "
            "VALUES (CAST(:t AS uuid), CAST(:p AS uuid), 'max_cost_per_question_usd', CAST('5' AS jsonb), 1, 'a', now())"
        )
        with pytest.raises(DBAPIError, match="ck_project_controls_value"):
            await _raw_insert(db, project, scope)
        user_number = (
            project.replace("project_controls", "user_controls")
            .replace(
                "(tenant_id, project_id, control_id, value, version, updated_by, updated_at)",
                "(tenant_id, project_id, actor, control_id, value, updated_at)",
            )
            .replace(
                "'max_cost_per_question_usd', CAST('5' AS jsonb), 1, 'a', now()",
                "'a', 'max_cost_per_question_usd', CAST('5' AS jsonb), now()",
            )
        )
        with pytest.raises(DBAPIError, match="ck_user_controls_value"):
            await _raw_insert(db, user_number, scope)
        project_only = (
            "INSERT INTO user_controls (tenant_id, project_id, actor, control_id, value, updated_at) "
            "VALUES (CAST(:t AS uuid), CAST(:p AS uuid), 'a', 'max_cost_per_month_usd', CAST('\"5\"' AS jsonb), now())"
        )
        with pytest.raises(DBAPIError, match="ck_user_controls_not_project_only"):
            await _raw_insert(db, project_only, scope)
        bad_version = project.replace("CAST('5' AS jsonb), 1", "CAST('\"5\"' AS jsonb), 0")
        with pytest.raises(DBAPIError, match="ck_project_controls_version"):
            await _raw_insert(db, bad_version, scope)
        unknown = project.replace("'max_cost_per_question_usd', CAST('5' AS jsonb)", "'nope', CAST('true' AS jsonb)")
        with pytest.raises(DBAPIError, match="ck_project_controls_id"):
            await _raw_insert(db, unknown, scope)
    finally:
        await factory.close()


@run
async def test_missing_project_raises_not_found():
    factory = _Factory()
    try:
        repo = PerCall(factory.database().uow, "controls")
        with pytest.raises(NotFoundError):
            await repo.set_project(make_scope(), "paid_models", True, locked=False, actor="a", now=BASE_TIME)
        with pytest.raises(NotFoundError):
            await repo.set_user(make_scope(), "a", "paid_models", True, BASE_TIME)
    finally:
        await factory.close()


@run
async def test_tenant_a_rows_invisible_to_tenant_b_with_same_project_id():
    factory = _Factory()
    try:
        db, scope = factory.database(), make_scope()
        other = Scope(tenant_id=make_scope().tenant_id, project_id=scope.project_id)
        await ensure_local_scope(db.uow, scope)
        repo = PerCall(db.uow, "controls")
        await repo.set_project(scope, "paid_models", True, locked=True, actor="a", now=BASE_TIME)
        await repo.set_user(scope, "actor-1", "always_cite", False, BASE_TIME)
        # The project id belongs to tenant A, so tenant B sees nothing and cannot write or clear.
        assert await repo.project_values(other) == ()
        assert await repo.user_values(other, "actor-1") == ()
        assert await repo.clear_project(other, "paid_models") is False
        assert await repo.clear_user(other, "actor-1", "always_cite") is False
        with pytest.raises(NotFoundError):
            await repo.set_project(other, "paid_models", False, locked=False, actor="b", now=BASE_TIME)
        (kept,) = await repo.project_values(scope)
        assert (kept.value, kept.locked, kept.version) == (True, True, 1)
        assert len(await repo.user_values(scope, "actor-1")) == 1
    finally:
        await factory.close()


@run
async def test_migration_0026_roundtrip():
    factory = _Factory()
    try:
        db = factory.database()
        # Alembic runs its own event loop, so it must not run on this test's loop.
        await asyncio.to_thread(run_migrations, _url(), "downgrade", "0025_run_usage")
        async with db.engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('project_controls') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('user_controls') IS NULL"))
        await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
        async with db.engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('project_controls') IS NOT NULL"))
            assert await connection.scalar(text("SELECT to_regclass('user_controls') IS NOT NULL"))
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == "0028_index_planned_chunks"
            )
    finally:
        await factory.close()
