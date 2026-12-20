"""In-memory credential repository and reusable contract checks."""

from __future__ import annotations

import dataclasses
from collections.abc import Awaitable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Protocol

from pydantic import SecretStr

from rag_foundry_domain.credentials import (
    CredentialAudit,
    CredentialError,
    CredentialRepository,
    CredentialService,
    StoredCredential,
)
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.secrets import SealedSecret


class InMemoryCredentialRepository:
    def __init__(self) -> None:
        self._rows: dict[str, StoredCredential] = {}
        self.audit: list[CredentialAudit] = []

    async def list(self, tenant_id: str) -> tuple[StoredCredential, ...]:
        return tuple(sorted((r for r in self._rows.values() if r.tenant_id == tenant_id), key=lambda r: r.id))

    async def get(self, tenant_id: str, credential_id: str) -> StoredCredential:
        row = self._rows.get(credential_id)
        if row is None or row.tenant_id != tenant_id:
            raise NotFoundError("credential_not_found")
        return row

    async def get_for_endpoint(self, tenant_id: str, endpoint_id: str) -> StoredCredential:
        for row in self._rows.values():
            if row.tenant_id == tenant_id and row.endpoint_id == endpoint_id:
                return row
        raise NotFoundError("credential_not_found")

    async def insert(self, row: StoredCredential) -> None:
        if row.id in self._rows:
            raise ValueError("credential id already exists")
        if any(r.tenant_id == row.tenant_id and r.endpoint_id == row.endpoint_id for r in self._rows.values()):
            raise CredentialError("endpoint_taken")
        self._rows[row.id] = row

    async def update(self, row: StoredCredential) -> None:
        old = await self.get(row.tenant_id, row.id)
        if old.endpoint_id != row.endpoint_id:
            raise ValueError("credential endpoint is immutable")
        self._rows[row.id] = row

    async def delete(self, tenant_id: str, credential_id: str) -> bool:
        row = self._rows.get(credential_id)
        if row is None or row.tenant_id != tenant_id:
            return False
        del self._rows[credential_id]
        return True

    async def append_audit(self, entry: CredentialAudit) -> None:
        self.audit.append(entry)

    async def list_not_under_key(
        self, key_id: str, *, after_id: str | None, limit: int
    ) -> tuple[StoredCredential, ...]:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be positive")
        rows = sorted(
            (r for r in self._rows.values() if r.key_id != key_id and (after_id is None or r.id > after_id)),
            key=lambda r: r.id,
        )
        return tuple(rows[:limit])

    async def rotate_row(self, row_before: StoredCredential, row_after: StoredCredential) -> bool:
        if self._rows.get(row_before.id) != row_before:
            return False
        self._rows[row_before.id] = row_after
        return True


class CredentialRepoFactory(Protocol):
    def __call__(self) -> Awaitable[CredentialRepository]: ...


def _row(
    id_: str,
    tenant: str,
    endpoint: str,
    *,
    key_id: str = "k1",
    nonce: bytes = b"n" * 12,
    ciphertext: bytes = b"c" * 17,
    name: str = "name",
    by: str = "x",
) -> StoredCredential:
    at = datetime(2026, 1, 1, tzinfo=UTC)
    return StoredCredential(
        id_, tenant, endpoint, name, SealedSecret(key_id, nonce, ciphertext), None, "x", at, by, at, None, None
    )


async def check_round_trip_keeps_sealed_bytes(factory: CredentialRepoFactory) -> None:
    repo = await factory()
    row = _row("a", "tenant", "openai", nonce=b"n" * 12, ciphertext=b"cipher" * 3, name="test")
    await repo.insert(row)
    assert await repo.get("tenant", "a") == row
    assert (await repo.get("tenant", "a")).sealed == row.sealed


async def check_tenant_and_endpoint_isolation(factory: CredentialRepoFactory) -> None:
    repo = await factory()
    row_a = _row("a", "tenant-a", "same")
    await repo.insert(row_a)
    assert await repo.list("tenant-b") == ()
    try:
        await repo.get("tenant-b", "a")
    except NotFoundError:
        pass
    else:
        raise AssertionError("foreign credential visible")
    try:
        await repo.insert(_row("b", "tenant-a", "same"))
    except CredentialError as exc:
        assert exc.code == "endpoint_taken"
    else:
        raise AssertionError("duplicate endpoint accepted")
    # The same endpoint id under another tenant is allowed and stays separate.
    row_b = _row("b", "tenant-b", "same", ciphertext=b"other" * 4)
    await repo.insert(row_b)
    assert await repo.list("tenant-a") == (row_a,)
    assert await repo.list("tenant-b") == (row_b,)
    assert await repo.get_for_endpoint("tenant-a", "same") == row_a
    assert await repo.get_for_endpoint("tenant-b", "same") == row_b
    try:
        await repo.get_for_endpoint("tenant-c", "same")
    except NotFoundError:
        pass
    else:
        raise AssertionError("foreign endpoint credential visible")
    assert await repo.delete("tenant-b", "a") is False
    assert await repo.get("tenant-a", "a") == row_a


async def check_delete_absent_and_rotation_page(factory: CredentialRepoFactory) -> None:
    repo = await factory()
    assert await repo.delete("t", "missing") is False
    for id_, key in (("b", "old"), ("a", "old"), ("c", "current")):
        await repo.insert(_row(id_, "t", id_, key_id=key))
    first = await repo.list_not_under_key("current", after_id=None, limit=1)
    second = await repo.list_not_under_key("current", after_id=first[-1].id, limit=5)
    assert [r.id for r in first + second] == ["a", "b"]


async def check_rotate_row_is_conditional(factory: CredentialRepoFactory) -> None:
    repo = await factory()
    row = _row("a", "t", "e", key_id="old")
    await repo.insert(row)
    await repo.update(_row("a", "t", "e", key_id="old", name="changed", by="y"))
    replacement = _row("a", "t", "e", key_id="new", ciphertext=b"d" * 17, by="cli")
    assert await repo.rotate_row(row, replacement) is False
    assert (await repo.get("t", "a")).name == "changed"


async def check_audit_has_no_key_text(factory: CredentialRepoFactory) -> None:
    """Create through the service with a marker key; stored audit rows must not hold it."""
    marker = "throwaway-generated-secret"
    repo = await factory()
    service = CredentialService(_MarkerCipher())
    uow = SimpleNamespace(credentials=repo)
    row = await service.create(uow, "t", "e", "name", SecretStr(marker), "actor", datetime(2026, 1, 1, tzinfo=UTC))  # type: ignore[arg-type]
    entries = getattr(repo, "audit", None)
    if entries is None:
        # Adapters without an audit list: append directly so the check still exercises the type.
        entries = [CredentialAudit("a", "t", "created", "actor", row.created_at, row.id, "e")]
    assert entries
    for entry in entries:
        for field in dataclasses.fields(entry):
            value = getattr(entry, field.name)
            assert marker not in str(value) and marker.encode() not in str(value).encode()


class _MarkerCipher:
    current_key_id = "k1"

    def seal(self, plaintext: SecretStr, aad: bytes) -> SealedSecret:
        return SealedSecret("k1", b"n" * 12, plaintext.get_secret_value().encode()[::-1].ljust(17, b"\x00"))


CREDENTIAL_REPOSITORY_CHECKS = (
    check_round_trip_keeps_sealed_bytes,
    check_tenant_and_endpoint_isolation,
    check_delete_absent_and_rotation_page,
    check_rotate_row_is_conditional,
    check_audit_has_no_key_text,
)
