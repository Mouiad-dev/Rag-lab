# ruff: noqa: E501
"""SQL saved pipeline repository: shared contract checks, concurrency and database guards."""

import asyncio
import functools
import os
import sys

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain.errors import PipelineError
    from rag_foundry_domain.pipeline_testing import ACTOR, PIPELINE_REPOSITORY_CHECKS, make_new_pipeline
    from rag_foundry_domain.pipelines import spec_sha256_of
    from rag_foundry_domain.testing import make_scope
    from rag_foundry_domain.uow_adapters import per_call_pipelines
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
        self._db, self._repo, self._seen = db, per_call_pipelines(db.uow), set()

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
        db = self.database()
        return _EnsuringRepo(db)

    async def close(self):
        for db in self.databases:
            await db.dispose()


@pytest.mark.parametrize(
    "check", PIPELINE_REPOSITORY_CHECKS if _URL else [None], ids=lambda c: getattr(c, "__name__", "none")
)
@run
async def test_pipeline_repository_check(check):
    factory = _Factory()
    try:
        await check(factory)
    finally:
        await factory.close()


@run
async def test_spec_json_is_byte_identical_and_hash_matches():
    factory = _Factory()
    try:
        repo, scope = await factory(), make_scope()
        spec = '{"z":1,  "a":[3,2,1],"b":"café ال"}'
        from rag_foundry_domain.pipelines import NewSavedPipeline

        new = NewSavedPipeline("bytes", "", spec, 1, spec_sha256_of(spec))
        created = await repo.create(scope, new, actor=ACTOR)
        got = await repo.get(scope, created.id)
        assert got.spec_json == spec and got.spec_json.encode() == spec.encode()
        assert spec_sha256_of(got.spec_json) == got.spec_sha256
        async with factory.database().sessionmaker() as session:
            stored = (
                await session.execute(
                    text("SELECT spec_sha256 FROM saved_pipeline_revisions WHERE pipeline_id = CAST(:i AS uuid)"),
                    {"i": created.id},
                )
            ).scalar_one()
        assert stored == spec_sha256_of(spec)
    finally:
        await factory.close()


@run
async def test_concurrent_add_revision_one_winner():
    factory = _Factory()
    try:
        repo, scope = await factory(), make_scope()
        created = await repo.create(scope, make_new_pipeline("race"), actor=ACTOR)
        results = await asyncio.gather(
            *(
                repo.add_revision(
                    scope, created.id, make_new_pipeline("race", tag=tag), expected_revision=1, actor=ACTOR
                )
                for tag in ("x", "y")
            ),
            return_exceptions=True,
        )
        wins = [r for r in results if not isinstance(r, BaseException)]
        losses = [r for r in results if isinstance(r, PipelineError)]
        assert len(wins) == 1 and len(losses) == 1 and losses[0].code == "revision_conflict"
        assert (await repo.get(scope, created.id)).revision == 2
    finally:
        await factory.close()


@run
async def test_database_guards_and_migration_roundtrip():
    factory = _Factory()
    try:
        repo, scope = await factory(), make_scope()
        created = await repo.create(scope, make_new_pipeline("guard"), actor=ACTOR)

        async def rejected(sql, params, message):
            with pytest.raises(DBAPIError, match=message):
                async with factory.database().sessionmaker() as session, session.begin():
                    await session.execute(text(sql), params)

        insert = (
            "INSERT INTO saved_pipeline_revisions (tenant_id, project_id, pipeline_id, revision, name, description, "
            "spec_json, spec_schema_version, spec_sha256, updated_by, created_at) VALUES "
            "(CAST(:t AS uuid), CAST(:p AS uuid), CAST(:i AS uuid), :r, 'n', '', :spec, 1, :h, 'a', now())"
        )
        base = {"t": scope.tenant_id, "p": scope.project_id, "i": created.id, "r": 2, "spec": "{}", "h": "a" * 64}
        await rejected(insert, {**base, "spec": "x" * 16385}, "ck_saved_pipeline_revisions_spec_size")
        await rejected(insert, {**base, "h": "A" * 64}, "ck_saved_pipeline_revisions_sha")
        await rejected(insert, {**base, "r": 0}, "ck_saved_pipeline_revisions_revision")
        await rejected(
            "INSERT INTO saved_pipelines (id, tenant_id, project_id, name, description, latest_revision, created_by, created_at, updated_at) "
            "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'n', '', 1, 'a', now(), now())",
            {},
            "fk_saved_pipelines_scope",
        )
        # Alembic runs its own event loop, so it must not run on this test's loop.
        await asyncio.to_thread(run_migrations, _url(), "downgrade", "0017_scout_off_topic")
        async with factory.databases[0].engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('saved_pipelines') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('saved_pipeline_revisions') IS NULL"))
        await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
        async with factory.databases[0].engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('saved_pipelines') IS NOT NULL"))
    finally:
        await factory.close()
