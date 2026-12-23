"""Durable handler that builds an index version from named views or from the views of an old version (ADR-0037 D11)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from rag_foundry_chunking import RecursiveChunker, RecursiveConfig
from rag_foundry_domain import IntakeError, NotFoundError
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_indexing import IndexService
from rag_foundry_jobs.index_build import INDEX_BUILD_TIMEOUT_S, IndexBuildJobPayload
from rag_foundry_jobs.ports import JobContext, JobError
from rag_foundry_providers.errors import ProviderError
from rag_foundry_providers.ports import EmbeddingModel

logger = logging.getLogger("rag_foundry_worker")


@dataclass(frozen=True)
class IndexBuildRuntime:
    uow: UnitOfWorkFactory
    index_service: IndexService
    embedder: EmbeddingModel


class IndexBuildJobHandler:
    payload_model = IndexBuildJobPayload
    needs_sandbox = None
    timeout_s = INDEX_BUILD_TIMEOUT_S

    def __init__(self, runtime_factory: Callable[[JobContext], Awaitable[IndexBuildRuntime]]) -> None:
        self._runtime_factory = runtime_factory

    async def run(self, ctx: JobContext, payload: IndexBuildJobPayload) -> None:
        runtime = await self._runtime_factory(ctx)
        try:
            if payload.extraction_view_ids is not None:
                view_ids = tuple(payload.extraction_view_ids)  # build() loads each view through the job's scope
            else:
                async with runtime.uow(read_only=True) as uow:
                    source = await uow.indexes.get_index_version(ctx.scope, payload.source_index_version_id)
                view_ids = tuple(source.extraction_view_ids)
            if runtime.embedder.profile.capabilities.local is not True:
                raise JobError("non_local_model", retryable=False)
            chunker = RecursiveChunker(
                RecursiveConfig(chunk_size=payload.chunk_size, chunk_overlap=payload.chunk_overlap)
            )
            version = await runtime.index_service.build(ctx.scope, view_ids, chunker, runtime.embedder)
        except NotFoundError:
            raise JobError("index_source_not_found", retryable=False) from None
        except ProviderError:
            raise JobError("provider_unavailable", retryable=True) from None
        except IntakeError as exc:
            raise JobError(exc.code if exc.code in JobError.CODES else "index_build_failed", retryable=False) from None
        logger.info("index_build_done index_version_id=%s chunk_count=%s", version.id, version.chunk_count)
