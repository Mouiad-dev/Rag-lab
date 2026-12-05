"""Record a real frozen-runner results file in the experiment store (nothing is generated)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError
from rag_foundry_core.settings import load_settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.errors import ExperimentError
from rag_foundry_domain.experiment_testing import InMemoryExperimentRunRepository
from rag_foundry_domain.experiments import RESULTS_MAX_BYTES, ExperimentRun, ExperimentRunRepository
from rag_foundry_evaluation import EvaluationError, summarize_results
from rag_foundry_storage.sql.database import open_database, run_db_main
from sqlalchemy.exc import OperationalError

RECORDED_BY = "local-cli"


def _read_results(path: Path) -> str:
    try:
        if path.stat().st_size > RESULTS_MAX_BYTES:
            raise ExperimentError("experiment_results_too_large")
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        raise ValueError("results_file_unreadable") from None


async def _record(repo: ExperimentRunRepository, results_json: str) -> tuple[ExperimentRun, bool]:
    new = summarize_results(results_json, recorded_by=RECORDED_BY)
    now = datetime.now(UTC)
    row = await repo.record(LOCAL_DEV_SCOPE, new, now)
    return row, row.recorded_at == now


async def _run(args: argparse.Namespace, results_json: str, memory_repo: ExperimentRunRepository | None):
    if args.store == "memory":
        return await _record(memory_repo or InMemoryExperimentRunRepository(), results_json)
    settings = load_settings()
    if settings.database_url is None:
        raise ConnectionError("store unavailable")
    async with open_database(settings.database_url) as database, database.uow() as uow:
        result = await _record(uow.experiments, results_json)
        await uow.commit()
        return result


def main(argv: Sequence[str] | None = None, *, memory_repo: ExperimentRunRepository | None = None) -> int:
    """`memory_repo` lets tests share one in-memory store across calls; the CLI never sets it."""
    parser = argparse.ArgumentParser(prog="rag-foundry-experiment")
    subparsers = parser.add_subparsers(dest="command", required=True)
    record = subparsers.add_parser("record")
    record.add_argument("--file", type=Path, required=True)
    record.add_argument("--store", choices=("memory", "sql"), default="memory")
    args = parser.parse_args(argv)
    try:
        results_json = _read_results(args.file)
        row, created = run_db_main(_run(args, results_json, memory_repo))
    except (ExperimentError, EvaluationError) as error:
        print(error.code)
        return 2
    except ValueError as error:
        print("results_file_unreadable" if str(error) == "results_file_unreadable" else "results_format_unsupported")
        return 2
    except (OperationalError, ConnectionError, TimeoutError, OSError):
        print("experiment_store_unavailable")
        return 2
    except ValidationError:
        print("results_format_unsupported")
        return 2
    print(f"id: {row.id}")
    print(f"run_id: {row.run_id}")
    print(f"results_sha256: {row.results_sha256}")
    print(f"recorded_by: {row.recorded_by}")
    print("created" if created else "existing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
