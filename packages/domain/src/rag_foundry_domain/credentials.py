"""Tenant-scoped provider credentials and their service operations."""

from __future__ import annotations

import string
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Literal, Protocol
from uuid import uuid4

from pydantic import SecretStr

from rag_foundry_domain.run_usage import require_utc
from rag_foundry_domain.secrets import SealedSecret, SecretCipher, SecretCipherError, credential_aad

if TYPE_CHECKING:
    from rag_foundry_domain.uow import UnitOfWork

CredentialAction = Literal["created", "renamed", "key_replaced", "deleted", "tested", "rotated"]
TestStatus = Literal["ok", "auth_failed", "unreachable", "failed", "not_tested"]


class CredentialError(Exception):
    def __init__(self, code: str, endpoint_id: str | None = None) -> None:
        self.code = code
        self.endpoint_id = endpoint_id
        super().__init__(code if endpoint_id is None else f"{code}: {endpoint_id}")


@dataclass(frozen=True)
class StoredCredential:
    id: str
    tenant_id: str
    endpoint_id: str
    name: str
    sealed: SealedSecret
    last4: str | None
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
    last_test_status: TestStatus | None
    last_tested_at: datetime | None

    @property
    def key_id(self) -> str:
        return self.sealed.key_id

    @property
    def nonce(self) -> bytes:
        return self.sealed.nonce

    @property
    def ciphertext(self) -> bytes:
        return self.sealed.ciphertext


@dataclass(frozen=True)
class CredentialAudit:
    id: str
    tenant_id: str
    action: CredentialAction
    actor: str
    at: datetime
    credential_id: str
    endpoint_id: str


@dataclass(frozen=True)
class RotatePage:
    rotated: int
    unavailable: int
    last_id: str | None


class CredentialRepository(Protocol):
    async def list(self, tenant_id: str) -> tuple[StoredCredential, ...]: ...
    async def get(self, tenant_id: str, credential_id: str) -> StoredCredential: ...
    async def get_for_endpoint(self, tenant_id: str, endpoint_id: str) -> StoredCredential: ...
    async def insert(self, row: StoredCredential) -> None: ...
    async def update(self, row: StoredCredential) -> None: ...
    async def delete(self, tenant_id: str, credential_id: str) -> bool: ...
    async def append_audit(self, entry: CredentialAudit) -> None: ...
    async def list_not_under_key(
        self, key_id: str, *, after_id: str | None, limit: int
    ) -> tuple[StoredCredential, ...]: ...
    async def rotate_row(self, row_before: StoredCredential, row_after: StoredCredential) -> bool:
        """Swap a row to its re-sealed form only if it is unchanged since it was read.

        SQL contract: a conditional UPDATE ... WHERE id = :id AND key_id = <old key_id>
        AND updated_at = <old updated_at> (or SELECT ... FOR UPDATE SKIP LOCKED on the row,
        then update). Return False when no row matched, so a concurrent rename, key
        replacement or delete is never overwritten with stale ciphertext.
        """
        ...


def _text(value: object, field: str, maximum: int = 128) -> str:
    if type(value) is not str or not 1 <= len(value) <= maximum or "|" in value:
        raise ValueError(f"invalid {field}")
    return value


def _name(value: object) -> str:
    if type(value) is not str or not 1 <= len(value) <= 80:
        raise CredentialError("invalid_name")
    return value


def _key(value: SecretStr) -> str:
    raw = value.get_secret_value()
    if not 8 <= len(raw) <= 512 or any(ch not in string.printable or ch.isspace() for ch in raw):
        raise CredentialError("invalid_key")
    return raw


class CredentialService:
    def __init__(self, cipher: SecretCipher) -> None:
        self._cipher = cipher

    @staticmethod
    def _audit(tenant: str, credential: str, endpoint: str, action: CredentialAction, actor: str, now: datetime):
        return CredentialAudit(str(uuid4()), tenant, action, actor, now, credential, endpoint)

    async def create(
        self,
        uow: UnitOfWork,
        tenant_id: str,
        endpoint_id: str,
        name: str,
        api_key: SecretStr,
        actor: str,
        now: datetime,
    ) -> StoredCredential:
        tenant_id, endpoint_id, actor = (
            _text(tenant_id, "tenant_id"),
            _text(endpoint_id, "endpoint_id"),
            _text(actor, "actor"),
        )
        name, raw = _name(name), _key(api_key)
        require_utc(now)
        credential_id = str(uuid4())
        sealed = self._cipher.seal(
            api_key, credential_aad(tenant_id, credential_id, endpoint_id, self._cipher.current_key_id)
        )
        row = StoredCredential(
            credential_id,
            tenant_id,
            endpoint_id,
            name,
            sealed,
            raw[-4:] if len(raw) >= 12 else None,
            actor,
            now,
            actor,
            now,
            None,
            None,
        )
        await uow.credentials.insert(row)
        await uow.credentials.append_audit(self._audit(tenant_id, credential_id, endpoint_id, "created", actor, now))
        return row

    async def _change(
        self,
        uow: UnitOfWork,
        tenant_id: str,
        credential_id: str,
        actor: str,
        now: datetime,
        action: CredentialAction,
        transform,
    ) -> StoredCredential:
        actor, tenant_id, credential_id = (
            _text(actor, "actor"),
            _text(tenant_id, "tenant_id"),
            _text(credential_id, "credential_id"),
        )
        require_utc(now)
        old = await uow.credentials.get(tenant_id, credential_id)
        row = transform(old, actor, now)
        await uow.credentials.update(row)
        await uow.credentials.append_audit(self._audit(tenant_id, credential_id, old.endpoint_id, action, actor, now))
        return row

    async def rename(
        self, uow: UnitOfWork, tenant_id: str, credential_id: str, name: str, actor: str, now: datetime
    ) -> StoredCredential:
        name = _name(name)
        return await self._change(
            uow,
            tenant_id,
            credential_id,
            actor,
            now,
            "renamed",
            lambda row, by, at: replace(row, name=name, updated_by=by, updated_at=at),
        )

    async def replace_key(
        self, uow: UnitOfWork, tenant_id: str, credential_id: str, api_key: SecretStr, actor: str, now: datetime
    ) -> StoredCredential:
        raw = _key(api_key)

        def transform(row, by, at):
            sealed = self._cipher.seal(
                api_key, credential_aad(row.tenant_id, row.id, row.endpoint_id, self._cipher.current_key_id)
            )
            return replace(
                row,
                sealed=sealed,
                last4=raw[-4:] if len(raw) >= 12 else None,
                updated_by=by,
                updated_at=at,
                last_test_status="not_tested",
                last_tested_at=None,
            )

        return await self._change(uow, tenant_id, credential_id, actor, now, "key_replaced", transform)

    async def delete(self, uow: UnitOfWork, tenant_id: str, credential_id: str, actor: str, now: datetime) -> bool:
        actor, tenant_id, credential_id = (
            _text(actor, "actor"),
            _text(tenant_id, "tenant_id"),
            _text(credential_id, "credential_id"),
        )
        require_utc(now)
        row = await uow.credentials.get(tenant_id, credential_id)
        await uow.credentials.delete(tenant_id, credential_id)
        await uow.credentials.append_audit(
            self._audit(tenant_id, credential_id, row.endpoint_id, "deleted", actor, now)
        )
        return True

    async def record_test(
        self, uow: UnitOfWork, tenant_id: str, credential_id: str, status: TestStatus, actor: str, now: datetime
    ) -> StoredCredential:
        if status not in {"ok", "auth_failed", "unreachable", "failed", "not_tested"}:
            raise CredentialError("invalid_test_status")
        row = await self._change(
            uow,
            tenant_id,
            credential_id,
            actor,
            now,
            "tested",
            lambda old, by, at: replace(old, last_test_status=status, last_tested_at=at, updated_by=by, updated_at=at),
        )
        return row

    async def resolve(
        self, uow: UnitOfWork, tenant_id: str, endpoint_ids: tuple[str, ...] | list[str]
    ) -> dict[str, SecretStr]:
        tenant_id = _text(tenant_id, "tenant_id")
        result = {}
        for endpoint_id in endpoint_ids:
            endpoint_id = _text(endpoint_id, "endpoint_id")
            row = await uow.credentials.get_for_endpoint(tenant_id, endpoint_id)
            try:
                result[endpoint_id] = self._cipher.open(
                    row.sealed, credential_aad(row.tenant_id, row.id, row.endpoint_id, row.key_id)
                )
            except SecretCipherError:
                raise CredentialError("credential_unavailable", endpoint_id) from None
        return result

    async def rotate_page(self, uow: UnitOfWork, after_id: str | None, limit: int, now: datetime) -> RotatePage:
        require_utc(now)
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be positive")
        rows = await uow.credentials.list_not_under_key(self._cipher.current_key_id, after_id=after_id, limit=limit)
        rotated = unavailable = 0
        last_id = rows[-1].id if rows else after_id
        for old in rows:
            try:
                plaintext = self._cipher.open(
                    old.sealed, credential_aad(old.tenant_id, old.id, old.endpoint_id, old.key_id)
                )
            except SecretCipherError:
                unavailable += 1
                continue
            sealed = self._cipher.seal(
                plaintext, credential_aad(old.tenant_id, old.id, old.endpoint_id, self._cipher.current_key_id)
            )
            new = replace(
                old,
                sealed=sealed,
                updated_by="cli",
                updated_at=now,
            )
            if await uow.credentials.rotate_row(old, new):
                await uow.credentials.append_audit(
                    self._audit(old.tenant_id, old.id, old.endpoint_id, "rotated", "cli", now)
                )
                rotated += 1
        return RotatePage(rotated, unavailable, last_id)
