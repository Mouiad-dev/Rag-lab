"""rag-foundry-auth user commands: create, reset, disable, bootstrap --username (P11.1-08)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from argon2 import PasswordHasher
from rag_foundry_api.auth_cli import main as auth_main
from rag_foundry_api.passwords import PasswordService
from rag_foundry_api.tokens import TOKEN_RE
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_domain.users import RefreshToken

TENANT = LOCAL_DEV_SCOPE.tenant_id
GOOD = "correct horse battery staple 42"
OTHER = "another long passphrase 77 zz"
PASSWORDS = PasswordService(PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))


def _run(coro):
    return asyncio.run(coro)


def _reader(*answers: str):
    queue = list(answers)

    def read(prompt: str) -> str:
        return queue.pop(0)

    return read


def _cli(factory, *argv: str, password: str | None = GOOD, second: str | None = None) -> int:
    answers = (password, second if second is not None else password) if password is not None else ()
    return auth_main(list(argv), factory=factory, read_password=_reader(*answers), passwords=PASSWORDS)


def _user(factory, username: str):
    async def get():
        async with factory(read_only=True) as uow:
            return await uow.users.find_by_username(username)

    return _run(get())


def _audit(factory, tenant: str = TENANT):
    async def rows():
        async with factory(read_only=True) as uow:
            return await uow.auth_audit.list(tenant)

    return _run(rows())


def _create(factory, name="alice", *extra: str) -> int:
    return _cli(factory, "create-user", "--username", name, "--display-name", "Alice", "--role", "member", *extra)


def test_bootstrap_username_creates_admin_without_forced_change(capsys):
    factory = InMemoryUnitOfWorkFactory()
    assert _cli(factory, "bootstrap", "--username", "Root", "--display-name", "Root Admin") == 0
    out, err = capsys.readouterr()
    assert out == "" and err == "created user root\n"
    row = _user(factory, "root")
    assert row.role == "admin" and row.must_change_password is False and row.display_name == "Root Admin"
    assert row.project_ids == (LOCAL_DEV_SCOPE.project_id,) and row.created_by == "root"
    assert PASSWORDS.verify(row.password_hash, GOOD)
    entries = _audit(factory)
    assert [(e.action, e.actor, e.user_id) for e in entries] == [("user_created", "root", row.id)]
    assert _cli(factory, "bootstrap", "--username", "second") == 2
    assert "users already exist in this tenant" in capsys.readouterr().err
    assert _user(factory, "second") is None


def test_plain_bootstrap_still_prints_a_token(capsys):
    factory = InMemoryUnitOfWorkFactory()
    assert auth_main(["bootstrap"], factory=factory) == 0
    out, err = capsys.readouterr()
    assert TOKEN_RE.fullmatch(out.strip()) is not None and out.startswith("ragf_")
    assert err.startswith("public_id: ")


def test_create_user_defaults_and_audit(capsys):
    factory = InMemoryUnitOfWorkFactory()
    assert _create(factory) == 0
    assert _create(factory, "bob", "--no-must-change") == 0
    assert _user(factory, "alice").must_change_password is True
    assert _user(factory, "bob").must_change_password is False
    alice = _user(factory, "alice")
    entries = [e for e in _audit(factory) if e.user_id == alice.id]
    assert [(e.action, e.actor) for e in entries] == [("user_created", "cli")]
    assert alice.created_by == "cli" and alice.password_changed_at.microsecond == 0


def test_create_user_policy_and_prompt_mismatch(capsys):
    factory = InMemoryUnitOfWorkFactory()
    weak = ["create-user", "--username", "weak", "--display-name", "W", "--role", "member"]
    assert _cli(factory, *weak, password="short") == 2
    assert "too_short" in capsys.readouterr().err
    assert (
        _cli(
            factory,
            "create-user",
            "--username",
            "mismatch",
            "--display-name",
            "M",
            "--role",
            "member",
            password=GOOD,
            second=OTHER,
        )
        == 2
    )
    assert "passwords do not match" in capsys.readouterr().err
    assert _user(factory, "weak") is None and _user(factory, "mismatch") is None
    assert _audit(factory) == []


def test_name_collisions(capsys):
    factory = InMemoryUnitOfWorkFactory()
    assert auth_main(["bootstrap", "--actor", "ci-bot"], factory=factory) == 0
    capsys.readouterr()
    assert _create(factory, "ci-bot") == 2
    assert "name already used" in capsys.readouterr().err
    assert _user(factory, "ci-bot") is None

    assert _create(factory, "carol") == 0
    capsys.readouterr()
    assert auth_main(["bootstrap", "--actor", "carol"], factory=factory) == 2
    out, err = capsys.readouterr()
    assert out == "" and "invalid input or token already exists" in err

    other_tenant = str(uuid.uuid4())
    assert auth_main(["bootstrap", "--actor", "carol", "--tenant", other_tenant], factory=factory) == 0
    assert TOKEN_RE.fullmatch(capsys.readouterr().out.strip()) is not None
    # A username is global: the same name cannot be a user in another tenant either.
    assert _create(factory, "carol", "--tenant", other_tenant) == 2


def _refresh(user, now):
    return RefreshToken(
        id=str(uuid.uuid4()),
        family_id=str(uuid.uuid4()),
        tenant_id=user.tenant_id,
        user_id=user.id,
        sha256=hashlib.sha256(str(uuid.uuid4()).encode()).hexdigest(),
        created_at=now,
        expires_at=now + timedelta(days=1),
    )


def _seed_refresh(factory, user):
    now = datetime.now(UTC)
    token = _refresh(user, now)

    async def add():
        async with factory() as uow:
            await uow.refresh_tokens.create(token)
            await uow.commit()

    _run(add())
    return token


def _active(factory, token) -> bool:
    async def check():
        async with factory(read_only=True) as uow:
            return await uow.refresh_tokens.family_active(token.tenant_id, token.family_id, datetime.now(UTC))

    return _run(check())


def test_reset_password_changes_row_revokes_and_audits(capsys):
    factory = InMemoryUnitOfWorkFactory()
    assert _create(factory, "alice", "--no-must-change") == 0
    before = _user(factory, "alice")
    token = _seed_refresh(factory, before)
    assert _active(factory, token)
    assert _cli(factory, "reset-password", "--username", "alice", password=OTHER) == 0
    after = _user(factory, "alice")
    assert after.password_hash != before.password_hash and PASSWORDS.verify(after.password_hash, OTHER)
    assert after.must_change_password is True and after.password_changed_at.microsecond == 0
    assert not _active(factory, token)
    assert [(e.action, e.actor) for e in _audit(factory) if e.action == "password_reset"] == [("password_reset", "cli")]
    assert _cli(factory, "reset-password", "--username", "alice", "--no-must-change", password=GOOD) == 0
    assert _user(factory, "alice").must_change_password is False


def test_disable_and_enable_user(capsys):
    factory = InMemoryUnitOfWorkFactory()
    assert _create(factory) == 0
    token = _seed_refresh(factory, _user(factory, "alice"))
    assert _cli(factory, "disable-user", "--username", "alice", password=None) == 0
    assert _user(factory, "alice").disabled is True and not _active(factory, token)
    assert _cli(factory, "disable-user", "--username", "alice", "--enable", password=None) == 0
    assert _user(factory, "alice").disabled is False
    actions = sorted(e.action for e in _audit(factory))
    assert actions == sorted(["user_created", "user_disabled", "user_enabled"])


@pytest.mark.parametrize(
    "argv",
    [["reset-password", "--username", "ghost"], ["disable-user", "--username", "ghost"]],
)
def test_unknown_user_exits_2(argv, capsys):
    assert _cli(InMemoryUnitOfWorkFactory(), *argv, password=GOOD) == 2
    assert "user not found" in capsys.readouterr().err


def test_password_stdin(monkeypatch, capsys):
    factory = InMemoryUnitOfWorkFactory()
    monkeypatch.setattr("sys.stdin", io.StringIO(GOOD + "\nignored\n"))

    def no_prompt(prompt):
        raise AssertionError("prompted")

    code = auth_main(
        ["create-user", "--username", "dave", "--display-name", "Dave", "--role", "admin", "--password-stdin"],
        factory=factory,
        read_password=no_prompt,
        passwords=PASSWORDS,
    )
    assert code == 0
    assert PASSWORDS.verify(_user(factory, "dave").password_hash, GOOD)


def test_password_never_printed_logged_or_audited(capsys, caplog):
    factory = InMemoryUnitOfWorkFactory()
    with caplog.at_level(logging.DEBUG):
        assert _cli(factory, "bootstrap", "--username", "root") == 0
        assert _create(factory) == 0
        assert _cli(factory, "reset-password", "--username", "alice", password=OTHER) == 0
        assert (
            _cli(
                factory, "create-user", "--username", "x1", "--display-name", "X", "--role", "member", password="weakpw"
            )
            == 2
        )
    out, err = capsys.readouterr()
    row = _user(factory, "alice")
    for secret in (GOOD, OTHER, "weakpw", row.password_hash):
        assert secret not in out + err + caplog.text + repr(_audit(factory))


def test_password_argument_does_not_exist(capsys):
    with pytest.raises(SystemExit) as stop:
        auth_main(
            [
                "create-user",
                "--password",
                "S3cretValue!",
                "--username",
                "eve",
                "--display-name",
                "E",
                "--role",
                "member",
            ],
            factory=InMemoryUnitOfWorkFactory(),
        )
    assert stop.value.code == 2
    err = capsys.readouterr().err
    assert "unrecognized" in err and "S3cretValue!" not in err and "--password" not in err.split("usage error")[1]


def test_password_does_not_abbreviate_to_password_stdin(monkeypatch, capsys):
    def no_stdin(*args):
        raise AssertionError("stdin was read")

    monkeypatch.setattr("sys.stdin", type("Sentinel", (), {"readline": no_stdin, "read": no_stdin})())
    factory = InMemoryUnitOfWorkFactory()
    with pytest.raises(SystemExit) as stop:
        auth_main(
            ["create-user", "--password", "--username", "eve", "--display-name", "E", "--role", "member"],
            factory=factory,
            read_password=_reader(),
            passwords=PASSWORDS,
        )
    assert stop.value.code == 2
    assert "unrecognized" in capsys.readouterr().err
    assert _user(factory, "eve") is None


@pytest.mark.parametrize("extra", [["--actor", "ops"], ["--days", "5"]])
def test_bootstrap_username_rejects_token_options(extra, capsys):
    factory = InMemoryUnitOfWorkFactory()
    assert _cli(factory, "bootstrap", "--username", "root", *extra) == 2
    assert "apply only to token bootstrap" in capsys.readouterr().err
    assert _user(factory, "root") is None


def test_checks_run_before_the_password_prompt(capsys):
    def no_prompt(prompt):
        raise AssertionError("prompted")

    factory = InMemoryUnitOfWorkFactory()
    assert auth_main(["reset-password", "--username", "ghost"], factory=factory, read_password=no_prompt) == 2
    assert "user not found" in capsys.readouterr().err
    assert _create(factory) == 0
    assert auth_main(["bootstrap", "--username", "root"], factory=factory, read_password=no_prompt) == 2
    assert "users already exist in this tenant" in capsys.readouterr().err
