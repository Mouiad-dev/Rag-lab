# ruff: noqa: E501
"""SQL run usage repository: shared contract checks, database guards, longest chunk, migration roundtrip."""

import asyncio
import functools
import os
import sys

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain.errors import NotFoundError
    from rag_foundry_domain.index_testing import make_chunk, make_new_index_version
    from rag_foundry_domain.run_usage import NewRunUsageStep
    from rag_foundry_domain.run_usage_testing import (
        BASE_TIME,
        RUN_USAGE_REPOSITORY_CHECKS,
        make_new_run_usage,
    )
    from rag_foundry_domain.testing import make_new_extraction, make_new_version, make_scope
    from rag_foundry_domain.uow_adapters import PerCall, per_call_documents, per_call_extractions, per_call_indexes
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
        self._db, self._repo, self._seen = db, PerCall(db.uow, "run_usage"), set()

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
    "check", RUN_USAGE_REPOSITORY_CHECKS if _URL else [None], ids=lambda c: getattr(c, "__name__", "none")
)
@run
async def test_run_usage_repository_check(check):
    factory = _Factory()
    try:
        # purge_before is global by design, so every shared check starts from empty run-usage tables.
        async with factory.database().engine.begin() as conn:
            await conn.execute(text("TRUNCATE run_usage_runs CASCADE"))
        await check(factory)
    finally:
        await factory.close()


@run
async def test_check_constraint_cascade_and_missing_project():
    factory = _Factory()
    try:
        repo, scope = await factory(), make_scope()
        steps = (NewRunUsageStep(step="generating", input_tokens=1, output_tokens=1, cached_tokens=0),)
        assert await repo.record(scope, make_new_run_usage("cascade", steps=steps), BASE_TIME)
        with pytest.raises(NotFoundError):
            await PerCall(factory.database().uow, "run_usage").record(make_scope(), make_new_run_usage(), BASE_TIME)
        params = {"t": scope.tenant_id, "p": scope.project_id}
        with pytest.raises(DBAPIError, match="ck_run_usage_runs_cost"):
            async with factory.database().sessionmaker() as session, session.begin():
                await session.execute(
                    text(
                        "INSERT INTO run_usage_runs (tenant_id, project_id, run_id, actor, technique_id, status, cost_usd, created_at) "
                        "VALUES (CAST(:t AS uuid), CAST(:p AS uuid), 'neg', 'a', 'T01', 'answered', -1, now())"
                    ),
                    params,
                )
        async with factory.database().sessionmaker() as session, session.begin():
            count = "SELECT count(*) FROM run_usage WHERE tenant_id = CAST(:t AS uuid) AND run_id = 'cascade'"
            assert await session.scalar(text(count), params) == 1
            await session.execute(
                text("DELETE FROM run_usage_runs WHERE tenant_id = CAST(:t AS uuid) AND run_id = 'cascade'"), params
            )
            assert await session.scalar(text(count), params) == 0
    finally:
        await factory.close()


@run
async def test_max_chunk_chars_counts_code_points():
    factory = _Factory()
    try:
        db = factory.database()
        scope, other = make_scope(), make_scope()
        for item in (scope, other):
            await ensure_local_scope(db.uow, item)
        docs, views, indexes = per_call_documents(db.uow), per_call_extractions(db.uow), per_call_indexes(db.uow)
        out = await docs.create_document_or_get(scope, make_new_version("max-chars"), display_name="d")
        view = (await views.create_view_or_get(scope, make_new_extraction(out.version, tag="max-chars"))).view
        version = await indexes.create_index_version(scope, make_new_index_version((view.id,)))
        assert await indexes.max_chunk_chars(scope, version.id) == 0
        arabic = "مرحبا"  # five Arabic letters, ten UTF-8 bytes
        assert all("؀" <= ch <= "ۿ" for ch in arabic)
        await indexes.add_chunks(
            scope,
            version.id,
            (make_chunk(view.id, 0, (1, 0, 0, 0), "abc"), make_chunk(view.id, 1, (0, 1, 0, 0), arabic)),
        )
        assert await indexes.max_chunk_chars(scope, version.id) == 5
        with pytest.raises(NotFoundError):
            await indexes.max_chunk_chars(other, version.id)
        with pytest.raises(NotFoundError):
            await indexes.max_chunk_chars(scope, "00000000-0000-4000-8000-000000000001")
    finally:
        await factory.close()


@run
async def test_migration_0025_roundtrip():
    factory = _Factory()
    try:
        db = factory.database()
        # Alembic runs its own event loop, so it must not run on this test's loop.
        await asyncio.to_thread(run_migrations, _url(), "downgrade", "0024_users_and_sessions")
        async with db.engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('run_usage') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('run_usage_runs') IS NULL"))
        await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
        async with db.engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('run_usage_runs') IS NOT NULL"))
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == "0028_index_planned_chunks"
            )
    finally:
        await factory.close()
