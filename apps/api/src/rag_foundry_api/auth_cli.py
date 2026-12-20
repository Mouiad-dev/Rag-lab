"""`rag-foundry-auth`: bootstrap an admin token or user, and manage users (ADR-0030 D4, RD3, RD5; ADR-0033).

The bootstrap token goes to stdout only; the public id goes to stderr. Passwords come from a prompt or one stdin
line, never from argv or the environment, and are never printed, logged, audited or stored in plain form.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
import typing
import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from rag_foundry_core.settings import load_settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.auth import ApiToken, AuthAuditEntry, check_actor
from rag_foundry_domain.credentials import CredentialService
from rag_foundry_domain.documents import new_id
from rag_foundry_domain.secrets import SecretCipher
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_domain.users import User, normalize_username
from rag_foundry_storage.secret_cipher import AesGcmSecretCipher

from rag_foundry_api.container import open_uow_factory
from rag_foundry_api.passwords import PasswordPolicyError, PasswordService
from rag_foundry_api.tokens import DEFAULT_DAYS, MAX_DAYS, new_token


class CliError(Exception):
    """An operator-facing refusal; the message is safe to print (never contains a password)."""


def _days(value: str) -> int:
    days = int(value)
    if not 1 <= days <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"days must be between 1 and {MAX_DAYS}")
    return days


async def bootstrap(
    factory: UnitOfWorkFactory,
    *,
    tenant: str,
    projects: tuple[str, ...],
    actor: str,
    days: int,
    now: datetime | None = None,
) -> tuple[str, str]:
    """Create an admin token and an audit row. Returns (token, public_id)."""
    check_actor(actor)
    at = now or datetime.now(UTC)
    token, public_id, sha = new_token()
    row = ApiToken(
        id=str(uuid.uuid4()),
        public_id=public_id,
        sha256=sha,
        tenant_id=tenant,
        project_ids=projects,
        actor_id=actor,
        role="admin",
        created_by=actor,
        created_at=at,
        expires_at=at + timedelta(days=days),
    )
    async with factory() as uow:
        existing = await uow.users.find_by_username(actor)
        if existing is not None and existing.tenant_id == tenant:
            raise ValueError("actor equals a username")
        await uow.tokens.create(row)
        await uow.auth_audit.append(
            AuthAuditEntry(
                id=str(uuid.uuid4()),
                tenant_id=tenant,
                action="bootstrap",
                actor=actor,
                at=at,
                token_id=row.id,
                project_id=projects[0],
            )
        )
        await uow.commit()
    return token, public_id


async def _with_database[T](operation: Callable[[UnitOfWorkFactory], Coroutine[object, object, T]]) -> T:
    settings = load_settings()
    if settings.database_url is None:
        raise SystemExit("RAG_FOUNDRY_DATABASE_URL is not set")
    async with open_uow_factory(settings) as factory:
        return await operation(factory)


def _run_db[T](coro: Coroutine[object, object, T]) -> T:
    """Run a database coroutine; psycopg async cannot use the Windows Proactor loop (same as run_db_main)."""
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        return runner.run(coro)


def _execute[T](
    factory: UnitOfWorkFactory | None, operation: Callable[[UnitOfWorkFactory], Coroutine[object, object, T]]
) -> T:
    if factory is not None:
        return asyncio.run(operation(factory))
    return _run_db(_with_database(operation))


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _obtain_password(args: argparse.Namespace, read_password: Callable[[str], str]) -> str:
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = read_password("Password: ")
        if read_password("Repeat password: ") != password:
            raise CliError("passwords do not match")
    if not password:
        raise CliError("empty password")
    return password


def _checked_hash(
    args: argparse.Namespace, username: str, passwords: PasswordService, read_password: Callable[[str], str]
) -> str:
    """Read a password, apply the policy and return its hash (the password itself goes no further)."""
    password = _obtain_password(args, read_password)
    try:
        passwords.check_policy(password, username)
    except PasswordPolicyError as error:
        raise CliError(f"password policy: {error.code}") from None
    return passwords.hash(password)


def _audit(tenant: str, action: str, actor: str, user_id: str, at: datetime) -> AuthAuditEntry:
    return AuthAuditEntry(id=new_id(), tenant_id=tenant, action=action, actor=actor, at=at, user_id=user_id)


async def _create_user(
    factory: UnitOfWorkFactory,
    *,
    tenant: str,
    username: str,
    display_name: str,
    role: str,
    projects: tuple[str, ...],
    password_hash: str,
    must_change: bool,
    created_by: str | None,
    first_admin: bool = False,
    now: datetime,
) -> None:
    taken = CliError("name already used")
    async with factory() as uow:
        if first_admin and await uow.users.list(tenant):
            raise CliError("users already exist in this tenant")
        if await uow.users.find_by_username(username) is not None:
            raise taken
        if await uow.tokens.actor_exists(tenant, username):
            raise taken
        actor = created_by or username
        row = User(
            id=new_id(),
            tenant_id=tenant,
            username=username,
            display_name=display_name,
            password_hash=password_hash,
            role=role,
            project_ids=projects,
            must_change_password=must_change,
            created_by=actor,
            created_at=now,
            password_changed_at=now,
        )
        try:
            await uow.users.create(row)
        except ValueError:
            raise taken from None
        await uow.auth_audit.append(_audit(tenant, "user_created", actor, row.id, now))
        await uow.commit()


async def _require_empty_tenant(factory: UnitOfWorkFactory, tenant: str) -> None:
    async with factory(read_only=True) as uow:
        if await uow.users.list(tenant):
            raise CliError("users already exist in this tenant")


async def _require_user(factory: UnitOfWorkFactory, username: str) -> None:
    async with factory(read_only=True) as uow:
        if await uow.users.find_by_username(username) is None:
            raise CliError("user not found")


async def _reset_password(factory: UnitOfWorkFactory, username: str, password_hash: str, must_change: bool) -> None:
    now = _now()
    async with factory() as uow:
        row = await uow.users.find_by_username(username)
        if row is None:
            raise CliError("user not found")
        await uow.users.set_password(row.tenant_id, row.id, password_hash, must_change, now.replace(microsecond=0))
        await uow.refresh_tokens.revoke_user(row.tenant_id, row.id, now)
        await uow.auth_audit.append(_audit(row.tenant_id, "password_reset", "cli", row.id, now))
        await uow.commit()


async def _set_disabled(factory: UnitOfWorkFactory, username: str, disabled: bool) -> None:
    now = _now()
    async with factory() as uow:
        row = await uow.users.find_by_username(username)
        if row is None:
            raise CliError("user not found")
        await uow.users.set_disabled(row.tenant_id, row.id, disabled)
        if disabled:
            await uow.refresh_tokens.revoke_user(row.tenant_id, row.id, now)
        action = "user_disabled" if disabled else "user_enabled"
        await uow.auth_audit.append(_audit(row.tenant_id, action, "cli", row.id, now))
        await uow.commit()


class _Parser(argparse.ArgumentParser):
    """No abbreviations; usage errors never echo the offending tokens (`--password X` must not print X)."""

    def __init__(self, **kwargs: object) -> None:
        kwargs["allow_abbrev"] = False
        super().__init__(**kwargs)  # type: ignore[arg-type]

    def error(self, message: str) -> typing.NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "usage error: invalid or unrecognized arguments\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="rag-foundry-auth")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_password_source(command: argparse.ArgumentParser) -> None:
        command.add_argument("--password-stdin", action="store_true", help="read the password from one stdin line")

    boot = sub.add_parser("bootstrap", help="create an admin token (or, with --username, the first admin user)")
    boot.add_argument("--tenant", default=LOCAL_DEV_SCOPE.tenant_id)
    boot.add_argument("--project", action="append", default=None)
    boot.add_argument("--actor", default=None)
    boot.add_argument("--days", type=_days, default=None)
    boot.add_argument("--username", default=None)
    boot.add_argument("--display-name", default=None)
    add_password_source(boot)

    create = sub.add_parser("create-user", help="create a user; the password is prompted")
    create.add_argument("--tenant", default=LOCAL_DEV_SCOPE.tenant_id)
    create.add_argument("--username", required=True)
    create.add_argument("--display-name", required=True)
    create.add_argument("--role", choices=("member", "admin"), required=True)
    create.add_argument("--project", action="append", default=None)
    create.add_argument("--no-must-change", action="store_true")
    add_password_source(create)

    reset = sub.add_parser("reset-password", help="set a new password and revoke the user's sessions")
    reset.add_argument("--username", required=True)
    reset.add_argument("--no-must-change", action="store_true")
    add_password_source(reset)

    disable = sub.add_parser("disable-user", help="disable a user (or re-enable with --enable)")
    disable.add_argument("--username", required=True)
    disable.add_argument("--enable", action="store_true")

    rotate = sub.add_parser("rotate-credentials", help="re-encrypt stored provider keys")
    rotate.add_argument("--batch", type=int, default=100)
    return parser


async def _rotate_credentials(factory: UnitOfWorkFactory, service: CredentialService, batch: int) -> tuple[int, int]:
    rotated_total = unavailable_total = 0
    while True:
        pass_rotated = pass_unavailable = 0
        after_id = None
        while True:

            async def page(f: UnitOfWorkFactory, cursor: str | None):
                async with f() as uow:
                    result = await service.rotate_page(uow, cursor, batch, _now())
                    await uow.commit()
                    return result

            result = await page(factory, after_id)
            pass_rotated += result.rotated
            pass_unavailable += result.unavailable
            if result.last_id is None or result.last_id == after_id:
                break
            after_id = result.last_id
        rotated_total += pass_rotated
        unavailable_total = pass_unavailable
        if pass_rotated == 0:
            break
    return rotated_total, unavailable_total


def _bootstrap_token(args: argparse.Namespace, factory: UnitOfWorkFactory | None) -> int:
    try:
        token, public_id = _execute(
            factory,
            lambda f: bootstrap(
                f,
                tenant=args.tenant,
                projects=tuple(args.project),
                actor=args.actor or "admin",
                days=args.days or DEFAULT_DAYS,
            ),
        )
    except ValueError:
        print("bootstrap failed: invalid input or token already exists", file=sys.stderr)
        return 2
    sys.stdout.write(token + "\n")
    sys.stdout.flush()
    print(f"public_id: {public_id}", file=sys.stderr)
    return 0


def _dispatch(
    args: argparse.Namespace,
    factory: UnitOfWorkFactory | None,
    read_password: Callable[[str], str],
    passwords: PasswordService,
    cipher: SecretCipher | None,
) -> int:
    now = _now()
    if args.command == "bootstrap":
        if args.username is None:
            return _bootstrap_token(args, factory)
        if args.actor is not None or args.days is not None:
            raise CliError("--actor and --days apply only to token bootstrap (without --username)")
        username = normalize_username(args.username)
        _execute(factory, lambda f: _require_empty_tenant(f, args.tenant))
        password_hash = _checked_hash(args, username, passwords, read_password)
        _execute(
            factory,
            lambda f: _create_user(
                f,
                tenant=args.tenant,
                username=username,
                display_name=args.display_name or username,
                role="admin",
                projects=tuple(args.project),
                password_hash=password_hash,
                must_change=False,
                created_by=None,
                first_admin=True,
                now=now,
            ),
        )
        print(f"created user {username}", file=sys.stderr)
    elif args.command == "create-user":
        username = normalize_username(args.username)
        password_hash = _checked_hash(args, username, passwords, read_password)
        _execute(
            factory,
            lambda f: _create_user(
                f,
                tenant=args.tenant,
                username=username,
                display_name=args.display_name,
                role=args.role,
                projects=tuple(args.project),
                password_hash=password_hash,
                must_change=not args.no_must_change,
                created_by="cli",
                now=now,
            ),
        )
        print(f"created user {username}", file=sys.stderr)
    elif args.command == "reset-password":
        username = normalize_username(args.username)
        _execute(factory, lambda f: _require_user(f, username))
        password_hash = _checked_hash(args, username, passwords, read_password)
        _execute(factory, lambda f: _reset_password(f, username, password_hash, not args.no_must_change))
        print(f"password reset for {username}", file=sys.stderr)
    elif args.command == "rotate-credentials":
        if args.batch < 1:
            raise CliError("batch must be positive")
        if cipher is None:
            raise CliError("key store is off")
        rotated, unavailable = _execute(
            factory, lambda f: _rotate_credentials(f, CredentialService(cipher), args.batch)
        )
        print(f"rotated: {rotated}")
        print(f"unavailable: {unavailable}")
        return 0 if unavailable == 0 else 1
    else:
        username = normalize_username(args.username)
        _execute(factory, lambda f: _set_disabled(f, username, not args.enable))
        print(f"{'enabled' if args.enable else 'disabled'} user {username}", file=sys.stderr)
    return 0


def main(
    argv: list[str] | None = None,
    *,
    factory: UnitOfWorkFactory | None = None,
    read_password: Callable[[str], str] = getpass.getpass,
    passwords: PasswordService | None = None,
    cipher: SecretCipher | None = None,
) -> int:
    args = _build_parser().parse_args(argv)
    active_cipher = cipher
    if args.command == "rotate-credentials":
        try:
            active_cipher = cipher or AesGcmSecretCipher.from_settings(load_settings())
        except (ValueError, ValidationError):
            print("key store config invalid", file=sys.stderr)
            return 2
        if active_cipher is None:
            print("key store is off", file=sys.stderr)
            return 2
    if not getattr(args, "project", None) and args.command in ("bootstrap", "create-user"):
        args.project = [LOCAL_DEV_SCOPE.project_id]
    try:
        return _dispatch(args, factory, read_password, passwords or PasswordService(), active_cipher)
    except CliError as error:
        print(str(error), file=sys.stderr)
        return 2
    except ValueError:
        token_path = args.command == "bootstrap" and args.username is None
        print(
            "bootstrap failed: invalid input or token already exists" if token_path else "invalid input",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
