"""SqlPageSetRepository tests. Need PostgreSQL: set RAGF_TEST_DATABASE_URL (postgresql+psycopg://...)."""

import asyncio
import functools
import os
import sys

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")

pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain import NotFoundError, new_id
    from rag_foundry_domain.page_sets import NewPageSet
    from rag_foundry_domain.testing import make_new_extraction, make_new_version, make_scope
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


def _url() -> SecretStr:
    assert _URL
    return SecretStr(_URL)


@pytest.fixture(scope="module", autouse=True)
def migrated():
    run_migrations(_url(), "upgrade", "head")


def _new(view_id: str, scheme: str = "pdfium-cropbox-v1") -> "NewPageSet":
    return NewPageSet(
        extraction_view_id=view_id,
        geometry_scheme=scheme,
        pdfium_version="156.0.8076.0",
        page_count=2,
        manifest_key="page-sets/m.json",
        manifest_sha256="b" * 64,
    )


class _Env:
    def __init__(self) -> None:
        self.db = create_database(_url())

    async def seed(self, *scopes):
        async with self.db.sessionmaker() as session, session.begin():
            await session.execute(
                text(
                    "TRUNCATE pdf_page_sets, index_version_views, index_versions, extraction_views, "
                    "document_versions, documents CASCADE"
                )
            )
        for scope in scopes:
            await ensure_local_scope(self.db.uow, scope)

    async def view(self, scope, tag="x") -> str:
        async with self.db.uow(read_only=False) as uow:
            ver = (await uow.documents.create_document_or_get(scope, make_new_version(tag), display_name="d")).version
            view = (await uow.extractions.create_view_or_get(scope, make_new_extraction(ver))).view
            await uow.commit()
        return view.id

    async def create(self, scope, new):
        async with self.db.uow(read_only=False) as uow:
            result = await uow.page_sets.create_or_get(scope, new)
            await uow.commit()
        return result

    async def find(self, scope, view_id, scheme="pdfium-cropbox-v1"):
        async with self.db.uow(read_only=True) as uow:
            return await uow.page_sets.find(scope, view_id, scheme)


@run
async def test_create_or_get_unique_key_and_find():
    env = _Env()
    try:
        scope = make_scope()
        await env.seed(scope)
        view_id = await env.view(scope)
        first = await env.create(scope, _new(view_id))
        again = await env.create(scope, _new(view_id))
        assert again == first and first.pdfium_version == "156.0.8076.0"
        assert await env.find(scope, view_id) == first
        other = await env.create(scope, _new(view_id, "other-scheme"))
        assert other.id != first.id
        async with env.db.sessionmaker() as session:
            assert await session.scalar(text("SELECT count(*) FROM pdf_page_sets")) == 2
    finally:
        await env.db.dispose()


@run
async def test_concurrent_create_or_get_returns_one_row():
    env = _Env()
    try:
        scope = make_scope()
        await env.seed(scope)
        view_id = await env.view(scope)
        results = await asyncio.gather(*(env.create(scope, _new(view_id)) for _ in range(5)))
        assert len({r.id for r in results}) == 1
    finally:
        await env.db.dispose()


@run
async def test_scope_filter_and_fk_scope():
    env = _Env()
    try:
        a, b = make_scope(), make_scope()
        a_other_project = a.model_copy(update={"project_id": new_id()})
        await env.seed(a, b, a_other_project)
        view_id = await env.view(a)
        created = await env.create(a, _new(view_id))
        for other in (b, a_other_project):
            assert await env.find(other, view_id) is None
            with pytest.raises(NotFoundError):
                await env.create(other, _new(view_id))
        assert await env.find(a, view_id) == created
    finally:
        await env.db.dispose()


@run
async def test_unknown_view_rejected_by_fk():
    env = _Env()
    try:
        scope = make_scope()
        await env.seed(scope)
        with pytest.raises(NotFoundError):
            await env.create(scope, _new(new_id()))
        with pytest.raises(DBAPIError):
            async with env.db.sessionmaker() as session, session.begin():
                await session.execute(
                    text(
                        "INSERT INTO pdf_page_sets (id, tenant_id, project_id, extraction_view_id, geometry_scheme, "
                        "pdfium_version, page_count, manifest_key, manifest_sha256) VALUES "
                        "(:i, :t, :p, :v, 's', 'v', 1, 'k', :h)"
                    ),
                    {"i": new_id(), "t": scope.tenant_id, "p": scope.project_id, "v": new_id(), "h": "c" * 64},
                )
    finally:
        await env.db.dispose()


@run
async def test_update_rejected_by_trigger():
    env = _Env()
    try:
        scope = make_scope()
        await env.seed(scope)
        view_id = await env.view(scope)
        row = await env.create(scope, _new(view_id))
        with pytest.raises(DBAPIError):
            async with env.db.sessionmaker() as session, session.begin():
                await session.execute(text("UPDATE pdf_page_sets SET page_count = 9 WHERE id = :i"), {"i": row.id})
    finally:
        await env.db.dispose()


def test_upgrade_downgrade():
    run_migrations(_url(), "downgrade", "0022_job_schedule_unique")

    @run
    async def check_down():
        db = create_database(_url())
        try:
            async with db.sessionmaker() as session:
                assert await session.scalar(text("SELECT to_regclass('pdf_page_sets')")) is None
                assert await session.scalar(text("SELECT to_regproc('pdf_page_sets_reject_update')")) is None
        finally:
            await db.dispose()

    try:
        check_down()
    finally:
        run_migrations(_url(), "upgrade", "head")

    @run
    async def check_up():
        db = create_database(_url())
        try:
            async with db.sessionmaker() as session:
                assert await session.scalar(text("SELECT to_regclass('pdf_page_sets')")) is not None
                assert (
                    await session.scalar(text("SELECT version_num FROM alembic_version")) == "0028_index_planned_chunks"
                )
        finally:
            await db.dispose()

    check_up()
