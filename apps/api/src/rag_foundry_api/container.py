"""Application resource construction and database lifecycle."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Literal

from rag_foundry_answering.runner import LocalRunner, ollama_model_factory
from rag_foundry_chunking import register_builtin_plugins
from rag_foundry_core.settings import Settings
from rag_foundry_domain import LOCAL_DEV_SCOPE, Scope
from rag_foundry_domain.controls_service import ControlsMonthlyCap
from rag_foundry_domain.credentials import CredentialService
from rag_foundry_domain.errors import RunError
from rag_foundry_domain.run_usage import MonthlyCapSource, NoMonthlyCap
from rag_foundry_domain.runtime_settings import RunSettings, RuntimeSettings
from rag_foundry_domain.secrets import SecretCipher
from rag_foundry_domain.settings_store import RuntimeSettingsService
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_indexing.retrievers import register_builtin_plugins as register_indexing_plugins
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_ingestion.extraction import ExtractionService
from rag_foundry_ingestion.intake import IntakeService
from rag_foundry_ingestion.page_sets import PageSetService
from rag_foundry_jobs.experiment_run import EXPERIMENT_RUN_JOB_TYPE, ExperimentRunJobPayload
from rag_foundry_jobs.extraction import EXTRACTION_JOB_TYPE, ExtractionJobPayload
from rag_foundry_jobs.index_build import INDEX_BUILD_JOB_TYPE, IndexBuildJobPayload
from rag_foundry_jobs.page_sets import PAGE_SET_JOB_TYPE, PageSetJobPayload
from rag_foundry_jobs.ports import JobError, JobQueue
from rag_foundry_jobs.registry import validate_job_payload
from rag_foundry_providers.adapters.ollama import ollama_embedding_profile
from rag_foundry_providers.capabilities import ModelProfile
from rag_foundry_providers.config import ProvidersConfig, ProvidersConfigError, load_providers_config
from rag_foundry_providers.errors import AdapterDependencyError
from rag_foundry_providers.messages import RerankResult
from rag_foundry_providers.ports import EmbeddingModel, Reranker
from rag_foundry_providers.sentence_transformers_rerank import SentenceTransformersCrossEncoder
from rag_foundry_scout.job import SCOUT_JOB_TYPE, ScoutRunPayload
from rag_foundry_scout.ports import ScoutStore
from rag_foundry_storage.secret_cipher import AesGcmSecretCipher
from rag_foundry_techniques.catalogue import Catalogue, load_catalogue
from rag_foundry_techniques.catalogue_path import resolve_catalogue_path
from rag_foundry_techniques.errors import TechniqueError
from rag_foundry_techniques.registry import TechniqueRegistry

from rag_foundry_api.errors import api_error
from rag_foundry_api.run_hub import RunHub

logger = logging.getLogger(__name__)


def _load_chunking_registry(settings: Settings) -> TechniqueRegistry | None:
    try:
        registry = TechniqueRegistry(load_catalogue(resolve_catalogue_path(settings.techniques_catalogue_path)))
        register_builtin_plugins(registry)
    except (TechniqueError, OSError, ValueError):
        logger.warning("technique_registry_unavailable")
        return None
    return registry


@dataclass(frozen=True)
class IndexingTechniques:
    catalogue: Catalogue
    registry: TechniqueRegistry


def _load_indexing_techniques(settings: Settings) -> IndexingTechniques | None:
    try:
        catalogue = load_catalogue(resolve_catalogue_path(settings.techniques_catalogue_path))
        registry = TechniqueRegistry(catalogue)
        register_indexing_plugins(registry)
    except (TechniqueError, OSError, ValueError):
        logger.warning("indexing_registry_unavailable")
        return None
    return IndexingTechniques(catalogue, registry)


def _load_providers_file(settings: Settings) -> tuple[Literal["unset", "loaded", "invalid"], ProvidersConfig | None]:
    if settings.providers_config_path is None:
        return "unset", None
    try:
        return "loaded", load_providers_config(settings.providers_config_path)
    except (ProvidersConfigError, OSError, ValueError):
        logger.warning("providers_config_invalid")
        return "invalid", None


def reranker_runtime_available(settings: Settings) -> bool:
    """Check only: a model folder exists and the optional packages are installed. Nothing is imported or loaded."""
    model_dir = settings.rerank_model_dir
    if model_dir is None or not model_dir.is_dir():
        return False
    try:
        return importlib.util.find_spec("sentence_transformers") is not None and (
            importlib.util.find_spec("torch") is not None
        )
    except (ImportError, ValueError):
        return False


class _SingleFlightReranker(Reranker):
    """Admit one rerank at a time per process (no waiting) and hide adapter dependency details."""

    def __init__(self, inner: Reranker) -> None:
        self._inner = inner
        self._gate = asyncio.Semaphore(1)
        self.profile = inner.profile

    async def rerank(self, query: str, documents: Sequence[str], *, top_n: int | None = None) -> RerankResult:
        if self._gate.locked():
            raise RunError("too_many_runs")
        async with self._gate:
            try:
                return await self._inner.rerank(query, documents, top_n=top_n)
            except AdapterDependencyError:
                logger.warning("reranker_unavailable")
                raise api_error(503, "reranker_unavailable", "reranker unavailable") from None


def build_reranker(settings: Settings) -> tuple[bool, Callable[[], Reranker | None]]:
    """Return availability and a factory that yields one shared local reranker, or None when unavailable."""
    if not reranker_runtime_available(settings):
        return False, lambda: None
    shared = _SingleFlightReranker(SentenceTransformersCrossEncoder(settings.rerank_model_dir))
    return True, lambda: shared


def validate_job(job_type: str, payload: dict) -> None:
    if job_type == SCOUT_JOB_TYPE:
        validate_job_payload(ScoutRunPayload, payload)
        return
    if job_type == PAGE_SET_JOB_TYPE:
        validate_job_payload(PageSetJobPayload, payload)
        return
    if job_type == INDEX_BUILD_JOB_TYPE:
        validate_job_payload(IndexBuildJobPayload, payload)
        return
    if job_type == EXPERIMENT_RUN_JOB_TYPE:
        validate_job_payload(ExperimentRunJobPayload, payload)
        return
    if job_type != EXTRACTION_JOB_TYPE:
        raise JobError("job_type_unknown", retryable=False)
    validate_job_payload(ExtractionJobPayload, payload)


@dataclass(frozen=True)
class AppContainer:
    settings: Settings
    intake: IntakeService | None
    anchors: AnchorService | None
    runs: LocalRunner | None
    scout: ScoutStore | None = None
    jobs: JobQueue | None = None
    extraction: ExtractionService | None = None
    chunking_registry: TechniqueRegistry | None = None
    providers_file: Literal["unset", "loaded", "invalid"] = "unset"
    providers_config: ProvidersConfig | None = None
    uow: UnitOfWorkFactory | None = None
    full_text_available: bool = False
    indexing: IndexingTechniques | None = None
    embedding_profile: ModelProfile = field(default_factory=ollama_embedding_profile)
    reranker_available: bool = False
    embedder_factory: Callable[..., EmbeddingModel] | None = None
    reranker_factory: Callable[[], Reranker | None] = lambda: None
    run_settings: Callable[[Scope], Awaitable[RunSettings]] | None = None
    run_hub: RunHub | None = None
    page_sets: PageSetService | None = None
    cap_source: MonthlyCapSource = field(default_factory=NoMonthlyCap)
    secret_cipher: SecretCipher | None = None
    credentials: CredentialService | None = None


@asynccontextmanager
async def open_container(
    settings: Settings, runtime_settings: tuple[RuntimeSettings, frozenset[str]]
) -> AsyncIterator[AppContainer]:
    base, file_keys = runtime_settings
    chunking_registry = _load_chunking_registry(settings)
    providers_file, providers_config = _load_providers_file(settings)
    secret_cipher = AesGcmSecretCipher.from_settings(settings)
    credentials = CredentialService(secret_cipher) if secret_cipher is not None else None
    indexing = _load_indexing_techniques(settings)
    reranker_available, reranker_factory = build_reranker(settings)
    if settings.database_url is None:
        yield AppContainer(
            settings,
            None,
            None,
            None,
            chunking_registry=chunking_registry,
            providers_file=providers_file,
            providers_config=providers_config,
            secret_cipher=secret_cipher,
            credentials=credentials,
            indexing=indexing,
            reranker_available=reranker_available,
            reranker_factory=reranker_factory,
        )
        return

    from rag_foundry_ingestion.extract import EXTRACTORS, ExtractionLimits
    from rag_foundry_storage.local_store import LocalObjectStore
    from rag_foundry_storage.sql.database import create_database
    from rag_foundry_storage.sql.job_queue import SqlJobQueue
    from rag_foundry_storage.sql.job_store import SqlJobStore
    from rag_foundry_storage.sql.scout_store import SqlScoutStore
    from rag_foundry_storage.sql.uow import ensure_local_scope

    database = create_database(settings.database_url)
    try:
        factory = database.uow
        store = LocalObjectStore(settings.object_store_root)
        intake = IntakeService(store, factory, max_bytes=settings.max_upload_bytes)
        anchors = AnchorService(store, factory, provider_namespace=settings.provider_namespace)
        cap_source = ControlsMonthlyCap(factory)
        runs = LocalRunner(
            factory,
            anchors,
            model_factory=ollama_model_factory(settings.ollama_base_url),
            base=base,
            file_keys=file_keys,
            cap_source=cap_source,
        )
        scout = SqlScoutStore(database)
        model_factory = ollama_model_factory(settings.ollama_base_url)

        def embedder_factory(ledger, budget, retry) -> EmbeddingModel:
            # Only the embedder is kept; the chat model of the factory is never called.
            return model_factory(ledger, budget, retry, base.answer.max_output_tokens)[1]

        async def run_settings(scope: Scope) -> RunSettings:
            async with factory(read_only=True) as uow:
                snap = await RuntimeSettingsService(base, file_keys=file_keys, repo=uow.settings).run_snapshot(scope)
            return snap.run

        jobs = SqlJobQueue(SqlJobStore(database), validate_job) if settings.job_engine == "postgres" else None
        extraction = ExtractionService(store, factory, extractors=EXTRACTORS, limits=ExtractionLimits())
        if settings.environment in ("dev", "test"):
            await ensure_local_scope(factory, LOCAL_DEV_SCOPE)
        yield AppContainer(
            settings,
            intake,
            anchors,
            runs,
            scout,
            jobs,
            extraction,
            chunking_registry,
            providers_file,
            providers_config,
            uow=factory,
            full_text_available=True,
            indexing=indexing,
            embedder_factory=embedder_factory,
            reranker_available=reranker_available,
            reranker_factory=reranker_factory,
            run_settings=run_settings,
            page_sets=PageSetService(store, factory),
            cap_source=cap_source,
            secret_cipher=secret_cipher,
            credentials=credentials,
            run_hub=RunHub(factory, runs),  # one hub per app; single process only (ADR-0029 D1)
        )
    finally:
        await database.dispose()


def build_secret_cipher(settings: Settings) -> SecretCipher | None:
    """Key-store cipher from settings, or None when the store is off (keeps storage imports in this module)."""
    return AesGcmSecretCipher.from_settings(settings)


@asynccontextmanager
async def open_uow_factory(settings: Settings) -> AsyncIterator[UnitOfWorkFactory]:
    """A bare unit-of-work factory for CLIs (no stores, no providers). Needs a configured database."""
    from rag_foundry_storage.sql.database import create_database

    database = create_database(settings.database_url)
    try:
        yield database.uow
    finally:
        await database.dispose()
