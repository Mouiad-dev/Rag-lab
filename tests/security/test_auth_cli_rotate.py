import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from pydantic import SecretStr
from rag_foundry_api.auth_cli import main
from rag_foundry_domain.credentials import CredentialService
from rag_foundry_domain.secrets import SealedSecret, SecretCipherError
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

NOW = datetime(2026, 12, 20, tzinfo=UTC)
KEYS = {"first": "throwaway-first-key", "second": "throwaway-second-key", "lost": "throwaway-lost-key"}


class FakeCipher:
    current_key_id = "current"

    def __init__(self, unavailable=()):
        self.unavailable = set(unavailable)

    def seal(self, plaintext, aad):
        return SealedSecret(self.current_key_id, b"n" * 12, plaintext.get_secret_value().encode())

    def open(self, sealed, aad):
        if sealed.key_id in self.unavailable:
            raise SecretCipherError("key_unknown")
        return SecretStr(sealed.ciphertext.decode())


def _seed(factory, cipher, endpoint, key_id):
    service = CredentialService(cipher)

    async def run():
        async with factory() as uow:
            row = await service.create(uow, "tenant", endpoint, endpoint, SecretStr(KEYS[endpoint]), "admin", NOW)
            await uow.credentials.update(replace(row, sealed=replace(row.sealed, key_id=key_id)))
            await uow.commit()
            return row.id

    return asyncio.run(run())


def _rows(factory):
    async def run():
        async with factory(read_only=True) as uow:
            return await uow.credentials.list("tenant")

    return asyncio.run(run())


def test_rotate_credentials_store_off_exits_two(monkeypatch, capsys):
    for name in ("RAG_FOUNDRY_SECRETS_KEY", "RAG_FOUNDRY_SECRETS_KEY_ID", "RAG_FOUNDRY_SECRETS_PREVIOUS_KEYS"):
        monkeypatch.delenv(name, raising=False)
    assert main(["rotate-credentials"], factory=InMemoryUnitOfWorkFactory()) == 2
    assert capsys.readouterr().err.strip() == "key store is off"


def test_rotate_credentials_reseals_rows_audits_and_reports_unavailable(capsys):
    factory = InMemoryUnitOfWorkFactory()
    seed_cipher = FakeCipher()
    ids = {
        endpoint: _seed(factory, seed_cipher, endpoint, "old" if endpoint != "lost" else "unknown") for endpoint in KEYS
    }
    cipher = FakeCipher(unavailable={"unknown"})

    assert main(["rotate-credentials", "--batch", "1"], factory=factory, cipher=cipher) == 1
    out, err = capsys.readouterr()
    assert out == "rotated: 2\nunavailable: 1\n" and err == ""
    assert all(secret not in out + err for secret in KEYS.values())
    rows = {row.endpoint_id: row for row in _rows(factory)}
    for endpoint in ("first", "second"):
        assert rows[endpoint].key_id == "current"
        assert rows[endpoint].updated_by == "cli"
    assert rows["lost"].key_id == "unknown"

    async def audits():
        async with factory(read_only=True) as uow:
            return uow.credentials.audit

    audit_rows = asyncio.run(audits())
    rotated = [entry for entry in audit_rows if entry.action == "rotated"]
    assert {(entry.credential_id, entry.actor) for entry in rotated} == {
        (ids["first"], "cli"),
        (ids["second"], "cli"),
    }


def test_malformed_secrets_key_only_affects_rotate(monkeypatch, capsys):
    from argon2 import PasswordHasher
    from rag_foundry_api.passwords import PasswordService

    bad = "not-a-valid-key-value-xyz"
    monkeypatch.setenv("RAG_FOUNDRY_SECRETS_KEY", bad)
    factory = InMemoryUnitOfWorkFactory()
    answers = iter(["correct horse battery staple 42"] * 2)
    code = main(
        ["create-user", "--username", "alice", "--display-name", "Alice", "--role", "member"],
        factory=factory,
        read_password=lambda _prompt: next(answers),
        passwords=PasswordService(PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)),
    )
    assert code == 0
    capsys.readouterr()
    assert main(["rotate-credentials"], factory=factory) == 2
    out, err = capsys.readouterr()
    assert err.strip() == "key store config invalid"
    assert bad not in out + err


class _FlakyRepo:
    def __init__(self, repo, skip_id):
        self._repo = repo
        self._skip_id = skip_id

    def __getattr__(self, name):
        return getattr(self._repo, name)

    async def rotate_row(self, before, after):
        if before.id == self._skip_id:
            return False
        return await self._repo.rotate_row(before, after)


def test_rotate_continues_past_a_concurrently_edited_row_on_a_full_page(capsys):
    factory = InMemoryUnitOfWorkFactory()
    seed_cipher = FakeCipher()
    ids = {endpoint: _seed(factory, seed_cipher, endpoint, "old") for endpoint in ("first", "second")}
    ids["lost"] = _seed(factory, seed_cipher, "lost", "old")
    skip = sorted(ids.values())[0]

    class Wrapped:
        def __init__(self, inner):
            self._inner = inner

        def __call__(self, *args, **kwargs):
            ctx = self._inner(*args, **kwargs)
            outer = self

            class Ctx:
                async def __aenter__(self):
                    uow = await ctx.__aenter__()
                    uow.credentials = _FlakyRepo(uow.credentials, skip)
                    return uow

                async def __aexit__(self, *exc):
                    return await ctx.__aexit__(*exc)

            del outer
            return Ctx()

    assert main(["rotate-credentials", "--batch", "3"], factory=Wrapped(factory), cipher=FakeCipher()) == 0
    out, _ = capsys.readouterr()
    assert out == "rotated: 2\nunavailable: 0\n"
    current = [row for row in _rows(factory) if row.key_id == "current"]
    assert len(current) == 2 and skip not in {row.id for row in current}
