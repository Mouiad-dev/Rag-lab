"""FastAPI dependency providers for application settings and services."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from rag_foundry_answering.runner import LocalRunner
from rag_foundry_core.settings import Settings
from rag_foundry_domain.runtime_settings import RuntimeSettings
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_domain.uow_adapters import per_call_indexes
from rag_foundry_indexing.playground import RetrievalPlayground
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_ingestion.extraction import ExtractionService
from rag_foundry_ingestion.intake import IntakeService
from rag_foundry_ingestion.page_sets import PageSetService
from rag_foundry_jobs.ports import JobQueue
from rag_foundry_providers.adapters.ollama import ollama_embedding_profile
from rag_foundry_providers.capabilities import ModelProfile
from rag_foundry_scout.ports import ScoutStore
from rag_foundry_techniques.registry import TechniqueRegistry

from rag_foundry_api.container import AppContainer, IndexingTechniques
from rag_foundry_api.errors import api_error
from rag_foundry_api.run_hub import RunHub


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def utc_now() -> datetime:
    return datetime.now(UTC)


def get_clock() -> Callable[[], datetime]:
    return utc_now


ClockDep = Annotated[Callable[[], datetime], Depends(get_clock)]


def get_container(request: Request) -> AppContainer | None:
    return getattr(request.state, "container", None)


ContainerDep = Annotated[AppContainer | None, Depends(get_container)]


def get_intake_service(container: ContainerDep):
    return container.intake if container else None


def get_anchor_service(container: ContainerDep):
    return container.anchors if container else None


def get_page_sets(container: ContainerDep):
    return container.page_sets if container else None


def get_run_service(container: ContainerDep):
    return container.runs if container else None


def get_run_hub(container: ContainerDep):
    return container.run_hub if container else None


def get_scout_store(container: ContainerDep):
    return container.scout if container else None


def get_job_queue(container: ContainerDep):
    return container.jobs if container else None


def get_extraction_service(container: ContainerDep):
    return container.extraction if container else None


def get_chunking_registry(container: ContainerDep):
    return container.chunking_registry if container else None


def get_uow(container: ContainerDep):
    return container.uow if container else None


def get_indexing(container: ContainerDep):
    return container.indexing if container else None


def get_full_text_available(container: ContainerDep) -> bool:
    return container.full_text_available if container else False


def get_embedding_profile(container: ContainerDep) -> ModelProfile:
    return container.embedding_profile if container else ollama_embedding_profile()


def get_reranker_available(container: ContainerDep) -> bool:
    return container.reranker_available if container else False


def get_playground(container: ContainerDep) -> RetrievalPlayground:
    if container is None or container.uow is None or container.anchors is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    if container.indexing is None:
        raise api_error(503, "technique_registry_unavailable", "technique registry is not available")
    if container.embedder_factory is None or container.run_settings is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return RetrievalPlayground(
        indexes=per_call_indexes(container.uow),
        anchors=container.anchors,
        embedder_factory=container.embedder_factory,
        reranker_factory=container.reranker_factory,
        run_settings=container.run_settings,
        catalogue=container.indexing.catalogue,
        registry=container.indexing.registry,
        embedding_profile=container.embedding_profile,
        full_text_available=container.full_text_available,
        reranker_available=container.reranker_available,
    )


def get_runtime(request: Request) -> tuple[RuntimeSettings, frozenset[str]]:
    return request.app.state.runtime_settings


SettingsDep = Annotated[Settings, Depends(get_settings)]
RuntimeDep = Annotated[tuple[RuntimeSettings, frozenset[str]], Depends(get_runtime)]
IntakeDep = Annotated[IntakeService | None, Depends(get_intake_service)]
AnchorsDep = Annotated[AnchorService | None, Depends(get_anchor_service)]
PageSetsDep = Annotated[PageSetService | None, Depends(get_page_sets)]
RunsDep = Annotated[LocalRunner | None, Depends(get_run_service)]
RunHubDep = Annotated[RunHub | None, Depends(get_run_hub)]
ScoutStoreDep = Annotated[ScoutStore | None, Depends(get_scout_store)]
JobsDep = Annotated[JobQueue | None, Depends(get_job_queue)]
ExtractionDep = Annotated[ExtractionService | None, Depends(get_extraction_service)]
ChunkingRegistryDep = Annotated[TechniqueRegistry | None, Depends(get_chunking_registry)]
UowDep = Annotated[UnitOfWorkFactory | None, Depends(get_uow)]
IndexingDep = Annotated[IndexingTechniques | None, Depends(get_indexing)]
FullTextDep = Annotated[bool, Depends(get_full_text_available)]
EmbeddingProfileDep = Annotated[ModelProfile, Depends(get_embedding_profile)]
RerankerAvailableDep = Annotated[bool, Depends(get_reranker_available)]
PlaygroundDep = Annotated[RetrievalPlayground, Depends(get_playground)]
