# ruff: noqa: E501
"""SQL experiment run repository: shared contract checks, concurrency, database guards, migration."""

import asyncio
import functools
import os
import sys

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain.experiment_testing import (
        BASE_TIME,
        EXPERIMENT_REPOSITORY_CHECKS,
        make_new_experiment_run,
    )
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
        self._db, self._repo, self._seen = db, PerCall(db.uow, "experiments"), set()

    def __getattr__(self, name):
        method = getattr(self._repo, name)

        async def call(scope, *args, **kwargs):
            if (scope.tenant_id, scope.project_id) not in self._seen:
                await ensure_local_scope(self._db.uow, scope)
                self._seen.add((scope.tenant_id, scope.project_id))
            return await method(scope, *args, **kwargs)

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
    "check", EXPERIMENT_REPOSITORY_CHECKS if _URL else [None], ids=lambda c: getattr(c, "__name__", "none")
)
@run
async def test_experiment_repository_check(check):
    factory = _Factory()
    try:
        await check(factory)
    finally:
        await factory.close()


@run
async def test_concurrent_record_leaves_one_row():
    factory = _Factory()
    try:
        first, second, scope = await factory(), await factory(), make_scope()
        new = make_new_experiment_run("race")
        rows = await asyncio.gather(*(repo.record(scope, new, BASE_TIME) for repo in (first, second, first, second)))
        assert len({row.id for row in rows}) == 1
        assert len(await first.list_runs(scope)) == 1
    finally:
        await factory.close()


@run
async def test_database_guards_and_migration_roundtrip():
    factory = _Factory()
    try:
        repo, scope = await factory(), make_scope()
        await repo.record(scope, make_new_experiment_run(), BASE_TIME)
        insert = (
            "INSERT INTO experiment_runs (id, tenant_id, project_id, run_id, dataset_id, dataset_version, "
            "code_version, techniques_json, splits_json, results_json, results_sha256, recorded_by, recorded_at) "
            "VALUES (gen_random_uuid(), CAST(:t AS uuid), CAST(:p AS uuid), :run_id, 'd', 'v', 'c', '[]', '[]', "
            ":results, :sha, 'a', now())"
        )

        async def rejected(params, message):
            with pytest.raises(DBAPIError, match=message):
                async with factory.database().sessionmaker() as session, session.begin():
                    await session.execute(text(insert), params)

        base = {
            "t": scope.tenant_id,
            "p": scope.project_id,
            "run_id": "run-0123456789abcdef",
            "results": "{}",
            "sha": "b" * 64,
        }
        await rejected({**base, "results": "x" * 4_194_305}, "ck_experiment_runs_results_size")
        await rejected({**base, "run_id": "run-XYZ"}, "ck_experiment_runs_run_id")
        await rejected({**base, "sha": "B" * 64}, "ck_experiment_runs_sha")
        await rejected({**base, "t": make_scope().tenant_id, "p": make_scope().project_id}, "fk_experiment_runs_scope")
        # Alembic runs its own event loop, so it must not run on this test's loop.
        await asyncio.to_thread(run_migrations, _url(), "downgrade", "0019_run_events_and_approvals")
        async with factory.databases[0].engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('experiment_runs') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('approval_requests') IS NOT NULL"))
        await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
        async with factory.databases[0].engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('experiment_runs') IS NOT NULL"))
            version = await connection.scalar(text("SELECT version_num FROM alembic_version"))
            assert version == "0028_index_planned_chunks"
    finally:
        await factory.close()
