"""`rag-foundry-auth bootstrap`: create the first admin token and print it once (ADR-0030 D4, RD3, RD5).

The token goes to stdout only; the public id goes to stderr. Nothing is logged or written to disk.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta

from rag_foundry_core.settings import load_settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.auth import ApiToken, AuthAuditEntry, check_actor
from rag_foundry_domain.uow import UnitOfWorkFactory

from rag_foundry_api.container import open_uow_factory
from rag_foundry_api.tokens import DEFAULT_DAYS, MAX_DAYS, new_token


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


async def _run_with_database(args: argparse.Namespace) -> tuple[str, str]:
    settings = load_settings()
    if settings.database_url is None:
        raise SystemExit("RAG_FOUNDRY_DATABASE_URL is not set")
    async with open_uow_factory(settings) as factory:
        return await bootstrap(
            factory,
            tenant=args.tenant,
            projects=tuple(args.project),
            actor=args.actor,
            days=args.days,
        )


def _run_db[T](coro: Coroutine[object, object, T]) -> T:
    """Run a database coroutine; psycopg async cannot use the Windows Proactor loop (same as run_db_main)."""
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        return runner.run(coro)


def main(argv: list[str] | None = None, *, factory: UnitOfWorkFactory | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rag-foundry-auth")
    sub = parser.add_subparsers(dest="command", required=True)
    boot = sub.add_parser("bootstrap", help="create an admin token and print it once")
    boot.add_argument("--tenant", default=LOCAL_DEV_SCOPE.tenant_id)
    boot.add_argument("--project", action="append", default=None)
    boot.add_argument("--actor", default="admin")
    boot.add_argument("--days", type=_days, default=DEFAULT_DAYS)
    args = parser.parse_args(argv)
    if not args.project:
        args.project = [LOCAL_DEV_SCOPE.project_id]
    try:
        if factory is not None:
            token, public_id = asyncio.run(
                bootstrap(
                    factory,
                    tenant=args.tenant,
                    projects=tuple(args.project),
                    actor=args.actor,
                    days=args.days,
                )
            )
        else:
            token, public_id = _run_db(_run_with_database(args))
    except ValueError:
        print("bootstrap failed: invalid input or token already exists", file=sys.stderr)
        return 2
    sys.stdout.write(token + "\n")
    sys.stdout.flush()
    print(f"public_id: {public_id}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
