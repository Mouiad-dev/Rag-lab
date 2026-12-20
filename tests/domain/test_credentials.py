import asyncio
import dataclasses
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from rag_foundry_domain.credentials import CredentialError, CredentialService
from rag_foundry_domain.credentials_testing import CREDENTIAL_REPOSITORY_CHECKS, InMemoryCredentialRepository
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.secrets import SealedSecret, SecretCipherError
from rag_foundry_domain.uow_adapters import per_call_credentials
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

NOW = datetime(2026, 1, 1, tzinfo=UTC)


class FakeCipher:
    current_key_id = "new"

    def __init__(self):
        self.aads = []
        self.bad_key_ids = set()

    def seal(self, plaintext, aad):
        self.aads.append(("seal", aad))
        value = plaintext.get_secret_value().encode()
        return SealedSecret(self.current_key_id, b"n" * 12, value[::-1])

    def open(self, sealed, aad):
        self.aads.append(("open", aad))
        if sealed.key_id in self.bad_key_ids:
            raise SecretCipherError("key_unknown")
        return SecretStr(sealed.ciphertext[::-1].decode())


@pytest.mark.parametrize("check", CREDENTIAL_REPOSITORY_CHECKS, ids=lambda check: check.__name__)
def test_in_memory_credentials_repository(check):
    async def factory():
        return InMemoryCredentialRepository()

    asyncio.run(check(factory))


@pytest.mark.parametrize("check", CREDENTIAL_REPOSITORY_CHECKS, ids=lambda check: check.__name__)
def test_per_call_credentials_adapter(check):
    async def factory():
        return per_call_credentials(InMemoryUnitOfWorkFactory(credentials=InMemoryCredentialRepository()))

    asyncio.run(check(factory))


def test_create_resolve_replace_and_key_validation():
    async def run():
        repo, cipher = InMemoryCredentialRepository(), FakeCipher()
        service = CredentialService(cipher)
        factory = InMemoryUnitOfWorkFactory(credentials=repo)
        secret = "A" * 12 + "Z9"
        async with factory() as uow:
            row = await service.create(uow, "tenant", "endpoint", "Primary", SecretStr(secret), "admin", NOW)
            await uow.commit()
        assert row.last4 == secret[-4:]
        assert secret not in repr(row) and secret not in repr(repo.audit[0])
        assert cipher.aads[0][1].decode() == f"rag-foundry/credential/v1|tenant|{row.id}|endpoint|new"
        async with factory(read_only=True) as uow:
            assert (await service.resolve(uow, "tenant", ["endpoint"]))["endpoint"].get_secret_value() == secret
        later = NOW + timedelta(minutes=1)
        async with factory() as uow:
            replaced = await service.replace_key(uow, "tenant", row.id, SecretStr("B" * 16), "admin", later)
            await uow.commit()
        assert replaced.last4 == "B" * 4
        assert replaced.updated_by == "admin" and replaced.updated_at == later
        assert replaced.last_test_status == "not_tested" and replaced.last_tested_at is None
        assert cipher.aads[-1][1].decode().endswith(f"|{row.id}|endpoint|new")
        bad = "no spaces key"
        async with factory() as uow:
            with pytest.raises(CredentialError) as error:
                await service.replace_key(uow, "tenant", row.id, SecretStr(bad), "admin", later)
        assert bad not in str(error.value)

    asyncio.run(run())


def test_endpoint_aad_rejects_separator():
    async def run():
        service = CredentialService(FakeCipher())
        with pytest.raises(ValueError):
            await service.create(
                InMemoryUnitOfWorkFactory()(), "t", "bad|endpoint", "name", SecretStr("throwaway-key"), "actor", NOW
            )

    asyncio.run(run())


def test_rotation_uses_old_and_new_aad_and_continues_after_unavailable():
    async def run():
        repo, cipher = InMemoryCredentialRepository(), FakeCipher()
        service = CredentialService(cipher)
        factory = InMemoryUnitOfWorkFactory(credentials=repo)
        # Rows use generated throwaway keys; one key id is deliberately unavailable.
        for endpoint, secret, key_id in (("a", "throwaway-secret-a", "old"), ("b", "throwaway-secret-b", "lost")):
            async with factory() as uow:
                row = await service.create(uow, "tenant", endpoint, "name", SecretStr(secret), "admin", NOW)
                stored = await uow.credentials.get("tenant", row.id)
                sealed = SealedSecret(key_id, stored.nonce, stored.ciphertext)
                await uow.credentials.update(replace(stored, sealed=sealed))
                await uow.commit()
        cipher.aads.clear()
        cipher.bad_key_ids.add("lost")
        async with factory() as uow:
            page = await service.rotate_page(uow, None, 20, NOW + timedelta(minutes=1))
            await uow.commit()
        assert page.rotated == 1 and page.unavailable == 1
        opened = [aad.decode() for kind, aad in cipher.aads if kind == "open"]
        sealed = [aad.decode() for kind, aad in cipher.aads if kind == "seal"]
        assert any(value.endswith("|a|old") for value in opened)
        assert any(value.endswith("|a|new") for value in sealed)
        assert repo.audit[-1].action == "rotated" and repo.audit[-1].actor == "cli"
        async with factory() as uow:
            second = await service.rotate_page(uow, None, 20, NOW + timedelta(minutes=2))
        assert (second.rotated, second.unavailable) == (0, 1)

    asyncio.run(run())


def _setup():
    repo, cipher = InMemoryCredentialRepository(), FakeCipher()
    return repo, cipher, CredentialService(cipher), InMemoryUnitOfWorkFactory(credentials=repo)


def test_each_write_adds_one_audit_row_with_fields():
    async def run():
        repo, _, service, factory = _setup()
        async with factory() as uow:
            row = await service.create(uow, "t", "ep", "n", SecretStr("throwaway-key-1"), "alice", NOW)
            await uow.commit()
        steps = (
            ("renamed", lambda u: service.rename(u, "t", row.id, "new", "bob", NOW)),
            ("key_replaced", lambda u: service.replace_key(u, "t", row.id, SecretStr("throwaway-key-2"), "carol", NOW)),
            ("tested", lambda u: service.record_test(u, "t", row.id, "ok", "dave", NOW)),
            ("deleted", lambda u: service.delete(u, "t", row.id, "erin", NOW)),
        )
        actors = {"renamed": "bob", "key_replaced": "carol", "tested": "dave", "deleted": "erin"}
        for action, step in steps:
            before = len(repo.audit)
            async with factory() as uow:
                await step(uow)
                await uow.commit()
            assert len(repo.audit) == before + 1
            entry = repo.audit[-1]
            assert (entry.action, entry.actor) == (action, actors[action])
            assert (entry.credential_id, entry.endpoint_id, entry.tenant_id) == (row.id, "ep", "t")

    asyncio.run(run())


def test_other_tenant_cannot_touch_credential_and_no_audit_added():
    async def run():
        repo, _, service, factory = _setup()
        async with factory() as uow:
            row = await service.create(uow, "a", "ep", "n", SecretStr("throwaway-key-1"), "alice", NOW)
            await uow.commit()
        audit_count = len(repo.audit)
        calls = (
            lambda u: service.rename(u, "b", row.id, "x", "mallory", NOW),
            lambda u: service.replace_key(u, "b", row.id, SecretStr("throwaway-key-2"), "mallory", NOW),
            lambda u: service.delete(u, "b", row.id, "mallory", NOW),
            lambda u: service.record_test(u, "b", row.id, "ok", "mallory", NOW),
            lambda u: service.resolve(u, "b", ["ep"]),
        )
        for call in calls:
            async with factory() as uow:
                with pytest.raises(NotFoundError):
                    await call(uow)
        assert len(repo.audit) == audit_count
        assert await repo.get("a", row.id) == row

    asyncio.run(run())


def test_resolve_wraps_cipher_error_and_names_only_endpoint():
    async def run():
        repo, cipher, service, factory = _setup()
        secret = "throwaway-key-1"
        async with factory() as uow:
            row = await service.create(uow, "t", "ep", "n", SecretStr(secret), "alice", NOW)
            await uow.commit()
        cipher.bad_key_ids.add(row.key_id)
        async with factory(read_only=True) as uow:
            with pytest.raises(CredentialError) as error:
                await service.resolve(uow, "t", ["ep"])
        assert error.value.code == "credential_unavailable"
        assert str(error.value) == "credential_unavailable: ep"
        assert secret not in str(error.value) and "key_unknown" not in str(error.value)
        assert error.value.__cause__ is None

    asyncio.run(run())


def test_rotate_row_false_is_not_counted_or_audited():
    async def run():
        repo, cipher, service, factory = _setup()
        async with factory() as uow:
            row = await service.create(uow, "t", "ep", "n", SecretStr("throwaway-key-1"), "alice", NOW)
            await uow.commit()
        await repo.update(replace(row, sealed=SealedSecret("old", row.nonce, row.ciphertext)))

        async def refuse(before, after):
            return False

        repo.rotate_row = refuse  # type: ignore[method-assign]
        audit_count = len(repo.audit)
        async with factory() as uow:
            page = await service.rotate_page(uow, None, 10, NOW)
            await uow.commit()
        assert page.rotated == 0 and page.unavailable == 0
        assert len(repo.audit) == audit_count
        assert (await repo.get("t", row.id)).key_id == "old"

    asyncio.run(run())


def test_no_field_of_row_or_audit_holds_key_text():
    async def run():
        repo, _, service, factory = _setup()
        secret = "throwaway-key-marker-9"
        async with factory() as uow:
            row = await service.create(uow, "t", "ep", "n", SecretStr(secret), "alice", NOW)
            await uow.commit()
        for item in (row, repo.audit[0]):
            assert secret not in repr(item)
            for field in dataclasses.fields(item):
                value = getattr(item, field.name)
                text = value.decode("latin-1") if isinstance(value, bytes) else str(value)
                assert secret not in text, field.name

    asyncio.run(run())


def test_sealed_is_single_source_for_key_id_nonce_ciphertext():
    sealed = SealedSecret("k", b"n" * 12, b"c")
    from rag_foundry_domain.credentials import StoredCredential

    stored = StoredCredential("i", "t", "e", "n", sealed, None, "x", NOW, "x", NOW, None, None)
    assert (stored.key_id, stored.nonce, stored.ciphertext) == ("k", b"n" * 12, b"c")
    assert "key_id" not in {f.name for f in dataclasses.fields(stored)}
