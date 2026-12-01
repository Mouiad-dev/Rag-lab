"""Run an offline Tech Scout dry run and print its cited Markdown report."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError
from rag_foundry_core.settings import load_settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_providers.budget import BudgetedChatModel, RunBudget
from rag_foundry_providers.capabilities import Capabilities
from rag_foundry_providers.fake import ScriptedStructuredChat, fake_chat_profile
from rag_foundry_scout.config import ScoutConfigError, load_scout_config
from rag_foundry_scout.fake import FakeFetcher
from rag_foundry_scout.memory import InMemoryScoutStore
from rag_foundry_scout.models import Candidate
from rag_foundry_scout.pipeline import run_scout
from rag_foundry_scout.ports import ScoutStoreError
from rag_foundry_scout.report import render_markdown
from rag_foundry_storage.sql.database import open_database, run_db_main
from rag_foundry_storage.sql.scout_store import SqlScoutStore
from rag_foundry_techniques.catalogue import load_catalogue
from rag_foundry_techniques.errors import CatalogueError
from sqlalchemy.exc import OperationalError

from rag_foundry_worker.catalogue_path import resolve_catalogue_path
from rag_foundry_worker.jobs.ports import JobError


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _load_fixtures(path: Path | None) -> tuple[tuple[Candidate, ...], tuple[dict[str, object] | str, ...]]:
    if path is None:
        return (), ()
    source = path / "fixtures.json" if path.is_dir() else path
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("candidates"), list):
            raise ValueError
        candidates = tuple(Candidate.model_validate_json(json.dumps(candidate)) for candidate in raw["candidates"])
        replies = raw.get("triage_replies", [])
        if not isinstance(replies, list) or any(not isinstance(item, (dict, str)) for item in replies):
            raise ValueError
        return candidates, tuple(replies)
    except (OSError, UnicodeError, ValueError, ValidationError, TypeError):
        raise ValueError("scout_config_invalid") from None


def _make_chat(config, replies):
    profile = fake_chat_profile("scout-fake").model_copy(
        update={
            "capabilities": Capabilities(
                streaming=True,
                tool_calling=False,
                structured_output=True,
                local=True,
            )
        }
    )
    budget = RunBudget(config.budget.max_usd_per_run)
    scripted = ScriptedStructuredChat(profile, replies)
    return BudgetedChatModel(scripted, budget, default_max_output_tokens=1200), budget


async def _run(args, config_path: Path, catalogue_path: Path) -> str:
    config = load_scout_config(config_path)
    if not config.enabled:
        raise ValueError("scout_config_invalid")
    candidates, replies = _load_fixtures(args.fixtures)
    catalogue = load_catalogue(catalogue_path)
    chat, budget = (None, None) if args.model == "none" else _make_chat(config, replies)
    fetchers = (FakeFetcher(candidates),)

    async def execute(store):
        report = await run_scout(
            LOCAL_DEV_SCOPE,
            config,
            fetchers,
            store,
            catalogue,
            lambda: datetime.now(UTC),
            chat=chat,
            budget=budget,
            dry_run=True,
        )
        return render_markdown(report) + f"\nstop_reason: {report.stop_reason}\n"

    if args.store == "memory":
        return await execute(InMemoryScoutStore())

    settings = load_settings()
    if settings.database_url is None:
        raise ValueError("scout_config_invalid")

    async def with_database():
        async with open_database(settings.database_url) as database:
            return await execute(SqlScoutStore(database))

    return await with_database()


def main(argv: Sequence[str] | None = None) -> int:
    root = _repo_root()
    parser = argparse.ArgumentParser(prog="rag-foundry-scout")
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run")
    run.add_argument("--dry-run", action="store_true", required=True)
    run.add_argument("--fixtures", type=Path)
    run.add_argument("--store", choices=("memory", "db"), default="memory")
    run.add_argument("--model", choices=("none", "fake"), default="none")
    run.add_argument("--config", type=Path, default=root / "config" / "scout.example.json")
    run.add_argument("--catalogue", type=Path, default=None, metavar="PATH")
    args = parser.parse_args(argv)
    try:
        configured = args.catalogue
        if configured is None:
            configured = load_settings().techniques_catalogue_path
        catalogue_path = resolve_catalogue_path(configured)
        report = run_db_main(_run(args, args.config, catalogue_path))
    except ScoutStoreError:
        print("scout_store_error")
        return 2
    except (OperationalError, ConnectionError, TimeoutError):
        print("scout_store_unavailable")
        return 2
    except (CatalogueError, ScoutConfigError, JobError, ValueError, OSError, ValidationError):
        print("scout_config_invalid")
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    print(report, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
