"""Worker entrypoint for configured durable job engines."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
import time
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from rag_foundry_answering.runner import LocalRunner, ollama_model_factory, retry_policy
from rag_foundry_core.settings import Settings, load_settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.controls_service import ControlsMonthlyCap
from rag_foundry_domain.runtime_settings import RuntimeSettings, load_runtime_settings_file
from rag_foundry_domain.settings_store import RuntimeSettingsService
from rag_foundry_indexing import IndexService
from rag_foundry_indexing.retrievers import register_builtin_plugins as register_indexing_plugins
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_jobs.experiment_run import EXPERIMENT_RUN_JOB_TYPE
from rag_foundry_jobs.extraction import EXTRACTION_JOB_TYPE
from rag_foundry_jobs.index_build import INDEX_BUILD_JOB_TYPE
from rag_foundry_jobs.page_sets import PAGE_SET_JOB_TYPE
from rag_foundry_jobs.ports import JobError
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_providers.adapters.ollama import ollama_embedding_profile
from rag_foundry_providers.budget import RunBudget
from rag_foundry_providers.config import Endpoint
from rag_foundry_providers.factories import default_adapter_registry
from rag_foundry_providers.ledger import RecordingEmbeddingModel, UsageLedger
from rag_foundry_providers.resilience import ResilientEmbeddingModel
from rag_foundry_sandbox import ContainerSandbox, CredentialBroker
from rag_foundry_sandbox.errors import SandboxError
from rag_foundry_sandbox.ports import Sandbox
from rag_foundry_scout.config import ScoutConfig, load_scout_config
from rag_foundry_storage.local_store import LocalObjectStore
from rag_foundry_storage.sql.database import Database, open_database, run_db_main
from rag_foundry_storage.sql.job_store import SqlJobStore
from rag_foundry_techniques.catalogue import load_catalogue
from rag_foundry_techniques.catalogue_path import resolve_catalogue_path
from sqlalchemy.exc import OperationalError

from rag_foundry_worker.experiment_answers import AnswerRuntime
from rag_foundry_worker.experiment_run_job import ExperimentRunJobHandler, ExperimentRunRuntime
from rag_foundry_worker.extraction_job import ExtractionJobHandler, build_extraction_service
from rag_foundry_worker.index_build_job import IndexBuildJobHandler, IndexBuildRuntime
from rag_foundry_worker.jobs.postgres import PostgresJobEngine, SqlScopeGuard
from rag_foundry_worker.page_set_job import PageSetJobHandler, build_page_set_service
from rag_foundry_worker.scout_job import ScoutJobHandler, ScoutJobRuntime
from rag_foundry_worker.scout_schedule import ensure_scout_schedule

logger = logging.getLogger("rag_foundry_worker")


async def _seed_scout_schedule_if_enabled(settings: Settings, config: ScoutConfig | None, engine: Any) -> None:
    if not settings.scout_schedule_enabled or config is None or not config.enabled:
        return
    await ensure_scout_schedule(settings.job_engine, engine, LOCAL_DEV_SCOPE, config.schedule_cron)


# File times and time.time() come from different clocks (on Windows they differ by some ms).
_CLOCK_SKEW_SECONDS = 1.0


def is_fresh(path: Path, max_age: float, now: float) -> bool:
    """Return True if path exists and its mtime is at most max_age seconds old (not in the future)."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return False
    return -_CLOCK_SKEW_SECONDS <= now - mtime <= max_age


def _touch(path: Path | None) -> None:
    if path is not None:
        path.touch()


def _build_sandbox(settings: Settings) -> Sandbox | None:
    if settings.sandbox_backend == "none":
        return None
    if settings.sandbox_image is None:  # Settings validation already rejects this
        raise JobError("sandbox_not_configured", retryable=False)
    try:
        return ContainerSandbox(
            settings.sandbox_image,
            root=settings.sandbox_root,
            broker=CredentialBroker(frozenset()),
        )
    except SandboxError:
        raise JobError("sandbox_not_configured", retryable=False) from None


async def _create_engine(settings: Settings, database: Database, registry: JobRegistry):
    guard = SqlScopeGuard(database)
    sandbox = _build_sandbox(settings)

    def clock() -> datetime:
        return datetime.now(UTC)

    if settings.job_engine == "postgres":
        return PostgresJobEngine(
            SqlJobStore(database),
            registry,
            guard,
            worker_id=str(uuid.uuid4()),
            poll_s=settings.worker_poll_seconds,
            clock=clock,
            sandbox=sandbox,
        )
    from rag_foundry_worker.jobs.temporal import create_temporal_engine

    return await create_temporal_engine(
        registry,
        guard,
        clock,
        address=settings.temporal_address,
        sandbox=sandbox,
    )


async def _heartbeat(stop: asyncio.Event, path: Path | None, poll_seconds: float) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
        except TimeoutError:
            _touch(path)


async def _serve(settings: Settings, heartbeat_file: Path | None) -> None:
    database_url = settings.database_url
    if database_url is None:
        raise JobError("database_url_missing", retryable=False)
    if settings.job_engine == "temporal" and settings.temporal_address is None:
        raise JobError("temporal_address_missing", retryable=False)

    async with open_database(database_url) as database:
        registry = JobRegistry()
        registry.register(
            EXTRACTION_JOB_TYPE,
            ExtractionJobHandler(
                lambda: build_extraction_service(LocalObjectStore(settings.object_store_root), database.uow)
            ),
        )
        registry.register(
            PAGE_SET_JOB_TYPE,
            PageSetJobHandler(
                lambda: build_page_set_service(LocalObjectStore(settings.object_store_root), database.uow)
            ),
        )

        async def index_build_runtime(ctx) -> IndexBuildRuntime:
            store = LocalObjectStore(settings.object_store_root)
            base, file_keys = (RuntimeSettings(), frozenset())
            if settings.runtime_config_path is not None:
                base, file_keys = load_runtime_settings_file(settings.runtime_config_path)
            async with database.uow(read_only=True) as uow:
                runtime = RuntimeSettingsService(base, file_keys=file_keys, repo=uow.settings)
                idx = await runtime.indexing(ctx.scope)
                run_settings = await runtime.run_settings(ctx.scope)
            anchors = AnchorService(store, database.uow, provider_namespace=settings.provider_namespace)
            embedder = ResilientEmbeddingModel(
                RecordingEmbeddingModel(
                    default_adapter_registry().build(
                        ollama_embedding_profile(),
                        Endpoint(id="ollama", adapter="ollama", base_url=settings.ollama_base_url, local=True),
                    ),
                    UsageLedger(),
                ),
                retry_policy(run_settings),
            )
            service = IndexService(store, database.uow, anchors, batch_size=idx.embed_batch_size)
            return IndexBuildRuntime(database.uow, service, embedder)

        registry.register(INDEX_BUILD_JOB_TYPE, IndexBuildJobHandler(index_build_runtime))

        async def experiment_run_runtime(ctx) -> ExperimentRunRuntime:
            store = LocalObjectStore(settings.object_store_root)
            base, file_keys = (RuntimeSettings(), frozenset())
            if settings.runtime_config_path is not None:
                base, file_keys = load_runtime_settings_file(settings.runtime_config_path)
            async with database.uow(read_only=True) as uow:
                runtime_settings = RuntimeSettingsService(base, file_keys=file_keys, repo=uow.settings)
                run_settings = await runtime_settings.run_settings(ctx.scope)
            embedder = ResilientEmbeddingModel(
                RecordingEmbeddingModel(
                    default_adapter_registry().build(
                        ollama_embedding_profile(),
                        Endpoint(id="ollama", adapter="ollama", base_url=settings.ollama_base_url, local=True),
                    ),
                    UsageLedger(),
                ),
                retry_policy(run_settings),
            )
            from rag_foundry_techniques.registry import TechniqueRegistry

            technique_registry = TechniqueRegistry(
                load_catalogue(resolve_catalogue_path(settings.techniques_catalogue_path))
            )
            register_indexing_plugins(technique_registry)
            # The same answer path as the Ask page. The local chat model also grades the answers.
            model_factory = ollama_model_factory(settings.ollama_base_url, adapters=default_adapter_registry())
            runner = LocalRunner(
                database.uow,
                AnchorService(store, database.uow, provider_namespace=settings.provider_namespace),
                model_factory=model_factory,
                base=base,
                file_keys=file_keys,
                cap_source=ControlsMonthlyCap(database.uow),
                record_usage=False,
            )
            judge_chat, _ = model_factory(
                UsageLedger(), RunBudget(Decimal("0")), retry_policy(run_settings), base.answer.max_output_tokens
            )
            return ExperimentRunRuntime(
                database.uow,
                store,
                embedder,
                technique_registry,
                settings.test_sets_dir,
                Path.cwd() if (Path.cwd() / ".git").exists() else None,
                AnswerRuntime(runner, judge_chat),
            )

        registry.register(EXPERIMENT_RUN_JOB_TYPE, ExperimentRunJobHandler(experiment_run_runtime))
        catalogue = None
        scout_config = None
        if settings.scout_config_path is not None:
            try:
                catalogue = load_catalogue(resolve_catalogue_path(settings.techniques_catalogue_path))
                scout_config = load_scout_config(settings.scout_config_path)
            except Exception:
                raise JobError("scout_config_invalid", retryable=False) from None

            from rag_foundry_domain.credentials import CredentialService
            from rag_foundry_storage.secret_cipher import AesGcmSecretCipher

            cipher = AesGcmSecretCipher.from_settings(settings)

            def scout_runtime(_ctx):
                async def key_loader(tenant_id, endpoint_ids):
                    if cipher is None:
                        return {}
                    async with database.uow(read_only=True) as uow:
                        return await CredentialService(cipher).resolve(uow, tenant_id, endpoint_ids)

                return ScoutJobRuntime(
                    scout_config_path=settings.scout_config_path,
                    providers_config_path=settings.providers_config_path,
                    catalogue=catalogue,
                    database=database,
                    github_token=settings.github_token,
                    key_loader=key_loader if cipher is not None else None,
                )

            registry.register("scout.run", ScoutJobHandler(scout_runtime))
        engine = await _create_engine(settings, database, registry)
        await _seed_scout_schedule_if_enabled(settings, scout_config, engine)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        if hasattr(signal, "SIGTERM") and sys.platform != "win32":
            try:
                loop.add_signal_handler(signal.SIGTERM, stop.set)
            except NotImplementedError:
                pass

        _touch(heartbeat_file)
        heartbeat = asyncio.create_task(_heartbeat(stop, heartbeat_file, settings.worker_poll_seconds))
        worker = asyncio.create_task(engine.run_worker(stop))
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            # Runner cancels the main task on Ctrl-C; let the worker drain before the
            # cancellation propagates and the database context disposes its engine.
            stop.set()
            await asyncio.shield(worker)
            raise
        finally:
            stop.set()
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rag-foundry-worker")
    parser.add_argument("--once", action="store_true", help="start, load settings and exit")
    parser.add_argument(
        "--heartbeat-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="touch this file at start and on every loop iteration",
    )
    parser.add_argument(
        "--check-heartbeat",
        type=Path,
        default=None,
        metavar="PATH",
        help="exit 0 if PATH is fresh, 1 otherwise; does not start the worker",
    )
    args = parser.parse_args(argv)
    if args.check_heartbeat is not None and (args.once or args.heartbeat_file is not None):
        parser.error("--check-heartbeat cannot be combined with --once or --heartbeat-file")

    settings = load_settings()

    if args.check_heartbeat is not None:
        max_age = 3 * settings.worker_poll_seconds + 5
        return 0 if is_fresh(args.check_heartbeat, max_age, time.time()) else 1

    logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s %(message)s")
    logger.info("worker started env=%s", settings.environment)
    logger.info("worker sandbox backend=%s", settings.sandbox_backend)
    if settings.sandbox_backend == "none":
        logger.info("jobs that need a sandbox fail with sandbox_not_configured")
    _touch(args.heartbeat_file)
    if args.once:
        return 0
    try:
        run_db_main(_serve(settings, args.heartbeat_file))
    except KeyboardInterrupt:
        return 0
    except JobError as exc:
        logger.error("worker failed code=%s error=%s", exc.code, type(exc).__name__)
        return 2
    except (OperationalError, ConnectionError, TimeoutError, OSError) as exc:
        logger.error("worker failed code=engine_unavailable error=%s", type(exc).__name__)
        return 2
    return 0
