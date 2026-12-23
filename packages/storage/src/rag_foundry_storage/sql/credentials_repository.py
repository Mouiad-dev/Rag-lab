# ruff: noqa: E501
"""Tenant-scoped SQL repository for encrypted provider credentials."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from rag_foundry_domain.credentials import CredentialAudit, CredentialError, StoredCredential
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.secrets import SealedSecret
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write


def _sqlstate(exc: IntegrityError) -> str | None:
    return getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)


def _constraint(exc: IntegrityError) -> str | None:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


def _stored(row: Any) -> StoredCredential:
    return StoredCredential(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        endpoint_id=row["endpoint_id"],
        name=row["name"],
        sealed=SealedSecret(row["key_id"], bytes(row["nonce"]), bytes(row["ciphertext"])),
        last4=row["last4"],
        created_by=row["created_by"],
        created_at=row["created_at"].astimezone(UTC),
        updated_by=row["updated_by"],
        updated_at=row["updated_at"].astimezone(UTC),
        last_test_status=row["last_test_status"],
        last_tested_at=row["last_tested_at"].astimezone(UTC) if row["last_tested_at"] else None,
    )


_COLUMNS = "id, tenant_id, endpoint_id, name, key_id, nonce, ciphertext, last4, created_by, created_at, updated_by, updated_at, last_test_status, last_tested_at"


class SqlCredentialRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: str) -> tuple[StoredCredential, ...]:
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM provider_credentials WHERE tenant_id = CAST(:t AS uuid) ORDER BY id"
                        ),
                        {"t": tenant_id},
                    )
                )
                .mappings()
                .all()
            )
        return tuple(_stored(row) for row in rows)

    async def get(self, tenant_id: str, credential_id: str) -> StoredCredential:
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM provider_credentials WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:id AS uuid)"
                        ),
                        {"t": tenant_id, "id": credential_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise NotFoundError("credential_not_found")
        return _stored(row)

    async def get_for_endpoint(self, tenant_id: str, endpoint_id: str) -> StoredCredential:
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM provider_credentials WHERE tenant_id = CAST(:t AS uuid) AND endpoint_id = :endpoint"
                        ),
                        {"t": tenant_id, "endpoint": endpoint_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise NotFoundError("credential_not_found")
        return _stored(row)

    async def insert(self, row: StoredCredential) -> None:
        params = self._params(row)
        try:
            async with write(self._session) as session:
                await session.execute(
                    text("""INSERT INTO provider_credentials
                    (id, tenant_id, endpoint_id, name, key_id, nonce, ciphertext, last4, created_by, created_at,
                     updated_by, updated_at, last_test_status, last_tested_at)
                    VALUES (CAST(:id AS uuid), CAST(:t AS uuid), :endpoint, :name, :key_id, :nonce, :ciphertext,
                     :last4, :created_by, :created_at, :updated_by, :updated_at, :status, :tested_at)"""),
                    params,
                )
        except IntegrityError as exc:
            if _sqlstate(exc) == "23505" and _constraint(exc) == "uq_provider_credentials_tenant_endpoint":
                raise CredentialError("endpoint_taken") from None
            raise

    async def update(self, row: StoredCredential) -> None:
        params = self._params(row)
        async with write(self._session) as session:
            result = await session.execute(
                text("""UPDATE provider_credentials SET name=:name, key_id=:key_id,
                nonce=:nonce, ciphertext=:ciphertext, last4=:last4, updated_by=:updated_by, updated_at=:updated_at,
                last_test_status=:status, last_tested_at=:tested_at
                WHERE tenant_id=CAST(:t AS uuid) AND id=CAST(:id AS uuid)"""),
                params,
            )
        if result.rowcount == 0:
            raise NotFoundError("credential_not_found")

    async def delete(self, tenant_id: str, credential_id: str) -> bool:
        async with write(self._session) as session:
            result = await session.execute(
                text("DELETE FROM provider_credentials WHERE tenant_id=CAST(:t AS uuid) AND id=CAST(:id AS uuid)"),
                {"t": tenant_id, "id": credential_id},
            )
        return result.rowcount == 1

    async def append_audit(self, entry: CredentialAudit) -> None:
        async with write(self._session) as session:
            await session.execute(
                text("""INSERT INTO credential_audit (id, tenant_id, action, actor, at, credential_id, endpoint_id)
                VALUES (CAST(:id AS uuid), CAST(:t AS uuid), :action, :actor, :at, CAST(:credential AS uuid), :endpoint)"""),
                {
                    "id": entry.id,
                    "t": entry.tenant_id,
                    "action": entry.action,
                    "actor": entry.actor,
                    "at": entry.at,
                    "credential": entry.credential_id,
                    "endpoint": entry.endpoint_id,
                },
            )

    async def list_not_under_key(
        self, key_id: str, *, after_id: str | None, limit: int
    ) -> tuple[StoredCredential, ...]:
        """List rows for the rotation CLI only; this global scan is not tenant-facing."""
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM provider_credentials WHERE key_id <> :current AND (CAST(:after AS uuid) IS NULL OR id > CAST(:after AS uuid)) ORDER BY id LIMIT :n"
                        ),
                        {"current": key_id, "after": after_id, "n": limit},
                    )
                )
                .mappings()
                .all()
            )
        return tuple(_stored(row) for row in rows)

    async def rotate_row(self, row_before: StoredCredential, row_after: StoredCredential) -> bool:
        """Conditional update on the whole row seen by the caller, so any concurrent change blocks rotation."""
        async with write(self._session) as session:
            result = await session.execute(
                text("""UPDATE provider_credentials SET key_id=:new_key, nonce=:n,
                ciphertext=:c, updated_by=:updated_by, updated_at=:now
                WHERE id=CAST(:id AS uuid) AND tenant_id=CAST(:t AS uuid) AND key_id=:old_key
                AND updated_at=:seen AND name=:old_name AND nonce=:old_nonce AND ciphertext=:old_cipher
                AND updated_by=:old_updated_by
                AND last4 IS NOT DISTINCT FROM CAST(:old_last4 AS text)
                AND last_test_status IS NOT DISTINCT FROM CAST(:old_status AS text)
                AND last_tested_at IS NOT DISTINCT FROM CAST(:old_tested_at AS timestamptz)"""),
                {
                    "new_key": row_after.key_id,
                    "n": row_after.nonce,
                    "c": row_after.ciphertext,
                    "updated_by": row_after.updated_by,
                    "now": row_after.updated_at,
                    "id": row_before.id,
                    "t": row_before.tenant_id,
                    "old_key": row_before.key_id,
                    "seen": row_before.updated_at,
                    "old_name": row_before.name,
                    "old_nonce": row_before.nonce,
                    "old_cipher": row_before.ciphertext,
                    "old_updated_by": row_before.updated_by,
                    "old_last4": row_before.last4,
                    "old_status": row_before.last_test_status,
                    "old_tested_at": row_before.last_tested_at,
                },
            )
        return result.rowcount == 1

    @staticmethod
    def _params(row: StoredCredential) -> dict[str, Any]:
        return {
            "id": row.id,
            "t": row.tenant_id,
            "endpoint": row.endpoint_id,
            "name": row.name,
            "key_id": row.key_id,
            "nonce": row.nonce,
            "ciphertext": row.ciphertext,
            "last4": row.last4,
            "created_by": row.created_by,
            "created_at": row.created_at,
            "updated_by": row.updated_by,
            "updated_at": row.updated_at,
            "status": row.last_test_status,
            "tested_at": row.last_tested_at,
        }
