# ruff: noqa: E501
"""PostgreSQL tests for encrypted provider credentials and their SQL repository."""

from __future__ import annotations

import asyncio
import functools
import os
import sys
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid5

import pytest
from pydantic import SecretStr

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_domain.credentials import CredentialService
    from rag_foundry_domain.credentials_testing import CREDENTIAL_REPOSITORY_CHECKS
    from rag_foundry_domain.errors import NotFoundError
    from rag_foundry_domain.secrets import SealedSecret
    from rag_foundry_domain.testing import make_scope
    from rag_foundry_domain.uow_adapters import PerCall
    from rag_foundry_storage.secret_cipher import AesGcmSecretCipher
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
    if _URL:
        run_migrations(_url(), "upgrade", "head")


@pytest.fixture(autouse=True)
def _clean_tables():
    if _URL:
        _truncate()


@run
async def _truncate():
    db = create_database(_url())
    try:
        async with db.engine.begin() as connection:
            await connection.execute(text("TRUNCATE provider_credentials, credential_audit"))
    finally:
        await db.dispose()


def _cipher():
    return AesGcmSecretCipher(("test-key", b"K" * 32), {})


class _MappedRepo:
    """Adapt text identifiers used by reusable checks to the UUID SQL schema."""

    def __init__(self, repo):
        self.repo = repo
        self._reverse: dict[str, str] = {}

    def _id(self, value):
        try:
            return str(UUID(value))
        except (ValueError, TypeError):
            mapped = str(UUID(int=int.from_bytes(str(value).encode().ljust(16, b"\x00"), "big")))
            self._reverse[mapped] = value
            return mapped

    def _row(self, row):
        return replace(row, id=self._id(row.id), tenant_id=self._id(row.tenant_id))

    def _out(self, row):
        return replace(
            row, id=self._reverse.get(row.id, row.id), tenant_id=self._reverse.get(row.tenant_id, row.tenant_id)
        )

    async def list(self, tenant_id):
        return tuple(self._out(r) for r in await self.repo.list(self._id(tenant_id)))

    async def get(self, tenant_id, credential_id):
        return self._out(await self.repo.get(self._id(tenant_id), self._id(credential_id)))

    async def get_for_endpoint(self, tenant_id, endpoint_id):
        return self._out(await self.repo.get_for_endpoint(self._id(tenant_id), endpoint_id))

    async def insert(self, row):
        await self.repo.insert(self._row(row))

    async def update(self, row):
        await self.repo.update(self._row(row))

    async def delete(self, tenant_id, credential_id):
        return await self.repo.delete(self._id(tenant_id), self._id(credential_id))

    async def append_audit(self, entry):
        await self.repo.append_audit(
            replace(
                entry,
                id=self._id(entry.id),
                tenant_id=self._id(entry.tenant_id),
                credential_id=self._id(entry.credential_id),
            )
        )

    async def list_not_under_key(self, key_id, *, after_id, limit):
        rows = await self.repo.list_not_under_key(
            key_id, after_id=self._id(after_id) if after_id else None, limit=limit
        )
        return tuple(self._out(r) for r in rows)

    async def rotate_row(self, before, after):
        return await self.repo.rotate_row(self._row(before), self._row(after))


class _Factory:
    def __init__(self):
        self.databases = []

    def database(self):
        db = create_database(_url())
        self.databases.append(db)
        return db

    async def __call__(self):
        db = self.database()
        return _MappedRepo(PerCall(db.uow, "credentials"))

    async def close(self):
        for db in self.databases:
            await db.dispose()


@pytest.mark.parametrize(
    "check", CREDENTIAL_REPOSITORY_CHECKS if _URL else [None], ids=lambda c: getattr(c, "__name__", "none")
)
@run
async def test_credentials_repository_check(check):
    factory = _Factory()
    try:
        await check(factory)
    finally:
        await factory.close()


@run
async def test_service_stores_no_plaintext_and_tenants_are_isolated():
    db, scope = create_database(_url()), make_scope()
    marker = "plain-key-marker-482913"
    cipher = _cipher()
    try:
        await ensure_local_scope(db.uow, scope)
        async with db.uow() as uow:
            row = await CredentialService(cipher).create(
                uow, scope.tenant_id, "endpoint-a", "test", SecretStr(marker), "test", datetime.now(UTC)
            )
            await uow.commit()
        async with db.engine.connect() as connection:
            for table in ("provider_credentials", "credential_audit"):
                rows = (await connection.execute(text(f"SELECT * FROM {table}"))).mappings().all()
                assert rows
                for stored in rows:
                    for value in stored.values():
                        assert marker not in str(value)
                        assert marker.encode() not in (value if isinstance(value, bytes) else str(value).encode())
        async with db.uow(read_only=True) as uow:
            assert await uow.credentials.list(str(uuid5(UUID("b4f92675-650c-4a48-966c-83a35a6da4c5"), "foreign"))) == ()
            with pytest.raises(NotFoundError):
                await uow.credentials.get(str(uuid5(UUID("b4f92675-650c-4a48-966c-83a35a6da4c5"), "foreign")), row.id)
    finally:
        await db.dispose()


@run
async def test_named_constraints_rotation_and_migration_roundtrip():
    db = create_database(_url())
    tenant = str(uuid5(UUID("d09007ab-16ad-492d-a519-898a179cd82e"), "constraint-tenant"))
    credential = str(uuid5(UUID("d09007ab-16ad-492d-a519-898a179cd82e"), "constraint-row"))
    try:
        async with db.engine.begin() as connection:
            await connection.execute(text("TRUNCATE provider_credentials, credential_audit"))
        async with db.engine.begin() as connection:
            with pytest.raises(DBAPIError, match="ck_provider_credentials_nonce_length"):
                await connection.execute(
                    text("""INSERT INTO provider_credentials
                    (id, tenant_id, endpoint_id, name, key_id, nonce, ciphertext, created_by, created_at, updated_by, updated_at)
                    VALUES (CAST(:id AS uuid), CAST(:t AS uuid), 'e', 'name', 'k1', :nonce, :cipher, 'test', now(), 'test', now())"""),
                    {"id": credential, "t": tenant, "nonce": b"n" * 11, "cipher": b"c" * 17},
                )
        async with db.engine.begin() as connection:
            for action, expected in (("rotated", True), ("bogus", False)):
                if not expected:
                    with pytest.raises(DBAPIError, match="ck_credential_audit_action"):
                        await connection.execute(
                            text("""INSERT INTO credential_audit
                            (id, tenant_id, action, actor, at, credential_id, endpoint_id)
                            VALUES (CAST(:id AS uuid), CAST(:t AS uuid), :action, 'cli', now(), CAST(:credential AS uuid), 'e')"""),
                            {
                                "id": str(uuid5(UUID(credential), action)),
                                "t": tenant,
                                "action": action,
                                "credential": credential,
                            },
                        )
                else:
                    await connection.execute(
                        text("""INSERT INTO credential_audit
                        (id, tenant_id, action, actor, at, credential_id, endpoint_id)
                        VALUES (CAST(:id AS uuid), CAST(:t AS uuid), :action, 'cli', now(), CAST(:credential AS uuid), 'e')"""),
                        {
                            "id": str(uuid5(UUID(credential), action)),
                            "t": tenant,
                            "action": action,
                            "credential": credential,
                        },
                    )
        async with db.uow() as uow:
            now = datetime.now(UTC)
            sealed = _cipher().seal(SecretStr("rotation-marker-2891"), b"aad")
            from rag_foundry_domain.credentials import StoredCredential

            row = StoredCredential(
                credential, tenant, "rotate-endpoint", "rotate", sealed, None, "test", now, "test", now, None, None
            )
            await uow.credentials.insert(row)
            stale = replace(row, name="changed", updated_at=datetime.now(UTC))
            await uow.credentials.update(stale)
            changed = replace(
                row,
                sealed=SealedSecret("new-key", b"x" * 12, b"x" * 17),
                updated_by="cli",
                updated_at=datetime.now(UTC),
            )
            assert await uow.credentials.rotate_row(row, changed) is False
            assert (await uow.credentials.get(tenant, credential)).name == "changed"
            await uow.commit()
        await asyncio.to_thread(run_migrations, _url(), "downgrade", "0026_controls")
        async with db.engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('provider_credentials') IS NULL"))
            assert await connection.scalar(text("SELECT to_regclass('credential_audit') IS NULL"))
        await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
        async with db.engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('provider_credentials') IS NOT NULL"))
            assert await connection.scalar(text("SELECT to_regclass('credential_audit') IS NOT NULL"))
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == "0028_index_planned_chunks"
            )
    finally:
        await db.dispose()
