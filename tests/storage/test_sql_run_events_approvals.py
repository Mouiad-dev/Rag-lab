# ruff: noqa: E501
"""SQL run event and approval repositories: shared contract checks, concurrency, database guards, migration."""

import asyncio
import functools
import os
import sys

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain.approval_testing import APPROVAL_REPOSITORY_CHECKS, HASH_A, NOW, make_request
    from rag_foundry_domain.errors import ApprovalError
    from rag_foundry_domain.run_event_testing import RUN_EVENT_REPOSITORY_CHECKS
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


def _scope_of(args, kwargs):
    first = args[0] if args else None
    if hasattr(first, "scope"):
        return first.scope  # append(event) and create(request)
    return first


class _EnsuringRepo:
    """Creates the tenant/project rows for any scope a shared check passes in."""

    def __init__(self, db, family):
        self._db, self._repo, self._seen = db, PerCall(db.uow, family), set()

    def __getattr__(self, name):
        method = getattr(self._repo, name)

        async def call(*args, **kwargs):
            scope = _scope_of(args, kwargs)
            if (scope.tenant_id, scope.project_id) not in self._seen:
                await ensure_local_scope(self._db.uow, scope)
                self._seen.add((scope.tenant_id, scope.project_id))
            return await method(*args, **kwargs)

        return call


class _Factory:
    def __init__(self, family):
        self.family, self.databases = family, []

    def database(self):
        db = create_database(_url())
        self.databases.append(db)
        return db

    async def __call__(self):
        return _EnsuringRepo(self.database(), self.family)

    async def close(self):
        for db in self.databases:
            await db.dispose()


@pytest.mark.parametrize(
    "check", RUN_EVENT_REPOSITORY_CHECKS if _URL else [None], ids=lambda c: getattr(c, "__name__", "none")
)
@run
async def test_run_event_repository_check(check):
    factory = _Factory("run_events")
    try:
        await check(factory)
    finally:
        await factory.close()


@pytest.mark.parametrize(
    "check", APPROVAL_REPOSITORY_CHECKS if _URL else [None], ids=lambda c: getattr(c, "__name__", "none")
)
@run
async def test_approval_repository_check(check):
    factory = _Factory("approvals")
    try:
        await check(factory)
    finally:
        await factory.close()


@run
async def test_concurrent_decide_exactly_one_success():
    factory = _Factory("approvals")
    try:
        repo, scope = await factory(), make_scope()
        created = await repo.create(make_request(scope))
        results = await asyncio.gather(
            *(
                repo.decide(scope, created.id, approve=approve, args_sha256=HASH_A, actor="bob", now=NOW)
                for approve in (True, False, True)
            ),
            return_exceptions=True,
        )
        wins = [r for r in results if not isinstance(r, BaseException)]
        losses = [r for r in results if isinstance(r, ApprovalError)]
        assert len(wins) == 1 and len(losses) == 2 and all(e.code == "approval_not_pending" for e in losses)
        assert (await repo.get(scope, created.id)) == wins[0]
    finally:
        await factory.close()


@run
async def test_database_guards_and_migration_roundtrip():
    factory = _Factory("approvals")
    try:
        repo, scope = await factory(), make_scope()
        created = await repo.create(make_request(scope))

        async def rejected(sql, params, message):
            with pytest.raises(DBAPIError, match=message):
                async with factory.database().sessionmaker() as session, session.begin():
                    await session.execute(text(sql), params)

        event = (
            "INSERT INTO run_events (tenant_id, project_id, run_id, seq, type, at, data_json) VALUES "
            "(CAST(:t AS uuid), CAST(:p AS uuid), 'r', :seq, 'step', now(), :data)"
        )
        ids = {"t": scope.tenant_id, "p": scope.project_id}
        await rejected(event, {**ids, "seq": 1, "data": "x" * 262145}, "ck_run_events_size")
        await rejected(event, {**ids, "seq": 0, "data": "{}"}, "ck_run_events_seq")
        await rejected(
            event,
            {"t": make_scope().tenant_id, "p": make_scope().project_id, "seq": 1, "data": "{}"},
            "fk_run_events_scope",
        )
        insert = (
            "INSERT INTO approval_requests (id, tenant_id, project_id, source_id, tool, args_json, args_sha256, "
            "call_actor, requested_at, expires_at, status, decided_by, decided_at) VALUES "
            "(gen_random_uuid(), CAST(:t AS uuid), CAST(:p AS uuid), 's', 'tool', :args, :h, 'a', now(), "
            "now() + interval '1 hour', :status, :by, :at)"
        )
        base = {**ids, "args": "{}", "h": "a" * 64, "status": "pending", "by": None, "at": None}
        await rejected(insert, {**base, "args": "x" * 16385}, "ck_approval_requests_args_size")
        await rejected(insert, {**base, "h": "A" * 64}, "ck_approval_requests_sha")
        await rejected(insert, {**base, "status": "expired", "by": "bob", "at": NOW}, "ck_approval_requests_status")
        await rejected(insert, {**base, "status": "approved", "at": NOW}, "ck_approval_requests_decided_by")
        await rejected(insert, {**base, "status": "approved", "by": "bob"}, "ck_approval_requests_decided_at")
        await rejected(insert, {**base, "by": "bob", "at": NOW}, "ck_approval_requests_decided_")
        await rejected(
            insert.replace("now() + interval '1 hour'", "now() - interval '1 hour'"),
            base,
            "ck_approval_requests_expiry",
        )
        assert (await repo.get(scope, created.id)).status == "pending"
        # Alembic runs its own event loop, so it must not run on this test's loop.
        await asyncio.to_thread(run_migrations, _url(), "downgrade", "0018_saved_pipelines")
        async with factory.databases[0].engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('run_events') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('approval_requests') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('saved_pipelines') IS NOT NULL"))
        await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
        async with factory.databases[0].engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('run_events') IS NOT NULL"))
            assert await connection.scalar(text("SELECT to_regclass('approval_requests') IS NOT NULL"))
            version = await connection.scalar(text("SELECT version_num FROM alembic_version"))
            assert version == "0028_index_planned_chunks"
            assert await connection.scalar(text("SELECT to_regclass('experiment_runs') IS NOT NULL"))
    finally:
        await factory.close()
