"""`rag-foundry-usage purge`: delete run-usage rows older than the retention window (ADR-0036 D8).

A command the owner runs by hand or from cron; there is no scheduled job and no API route for it.
Only counts and dates are printed, never row contents or question text.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import typing
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta

from rag_foundry_core.settings import Settings, load_settings
from rag_foundry_domain.errors import StoreError
from rag_foundry_domain.uow import UnitOfWorkFactory

from rag_foundry_api.container import open_uow_factory

MIN_DAYS = 30
MAX_DAYS = 3650


class _Parser(argparse.ArgumentParser):
    """Usage errors never echo the offending tokens; exit code 2 like `rag-foundry-auth`."""

    def __init__(self, **kwargs: object) -> None:
        kwargs["allow_abbrev"] = False
        super().__init__(**kwargs)  # type: ignore[arg-type]

    def error(self, message: str) -> typing.NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "usage error: invalid or unrecognized arguments\n")


def _days(value: str) -> int:
    days = int(value)
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"days must be between {MIN_DAYS} and {MAX_DAYS}")
    return days


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="rag-foundry-usage")
    sub = parser.add_subparsers(dest="command", required=True)
    purge = sub.add_parser(
        "purge",
        help="delete usage runs (and their steps) older than the retention window; prints the count",
    )
    purge.add_argument(
        "--days",
        type=_days,
        default=None,
        help=f"retention in days ({MIN_DAYS}..{MAX_DAYS}); default RAG_FOUNDRY_USAGE_RETENTION_DAYS",
    )
    return parser


async def purge(factory: UnitOfWorkFactory, *, cutoff: datetime) -> int:
    async with factory() as uow:
        deleted = await uow.run_usage.purge_before(cutoff)
        await uow.commit()
    return deleted


def _run_db[T](coro: Coroutine[object, object, T]) -> T:
    """Run a database coroutine; psycopg async cannot use the Windows Proactor loop (same as rag-foundry-auth)."""
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        return runner.run(coro)


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def main(
    argv: list[str] | None = None,
    *,
    factory: UnitOfWorkFactory | None = None,
    now: datetime | None = None,
) -> int:
    args = _build_parser().parse_args(argv)
    try:
        settings = load_settings()
    except ValueError:
        print("settings invalid", file=sys.stderr)
        return 1
    if factory is None and settings.database_url is None:
        print("RAG_FOUNDRY_DATABASE_URL is not set", file=sys.stderr)
        return 1
    days = args.days if args.days is not None else settings.usage_retention_days
    cutoff = (now or _now()) - timedelta(days=days)
    try:
        if factory is not None:
            deleted = asyncio.run(purge(factory, cutoff=cutoff))
        else:
            deleted = _run_db(_purge_from_settings(settings, cutoff))
    except StoreError as error:
        print(f"purge failed: {error.code}", file=sys.stderr)
        return 1
    except ValueError:
        print("invalid input", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - driver errors carry host/user text; print a fixed code only
        print("purge failed: store_error", file=sys.stderr)
        return 1
    print(f"deleted {deleted} usage runs older than {cutoff:%Y-%m-%d} UTC")
    return 0


async def _purge_from_settings(settings: Settings, cutoff: datetime) -> int:
    async with open_uow_factory(settings) as factory:
        return await purge(factory, cutoff=cutoff)


if __name__ == "__main__":
    sys.exit(main())
