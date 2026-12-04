"""Durable handler for extracting one document version."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rag_foundry_domain import NotFoundError, ObjectStore
from rag_foundry_domain.errors import ExtractionError
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_ingestion.extract import EXTRACTORS, ExtractionLimits
from rag_foundry_ingestion.extraction import ExtractionService
from rag_foundry_jobs.extraction import ExtractionJobPayload
from rag_foundry_jobs.ports import JobContext, JobError


def build_extraction_service(store: ObjectStore, uow: UnitOfWorkFactory) -> ExtractionService:
    return ExtractionService(store, uow, extractors=EXTRACTORS, limits=ExtractionLimits())


class ExtractionJobHandler:
    payload_model = ExtractionJobPayload
    needs_sandbox = None
    timeout_s = 300

    def __init__(self, service_factory: Callable[[], Any]) -> None:
        self._service_factory = service_factory

    async def run(self, ctx: JobContext, payload: ExtractionJobPayload) -> None:
        try:
            service = self._service_factory()
            await service.extract(ctx.scope, payload.document_id, payload.version_id)
        except ExtractionError as exc:
            if exc.code == "unsupported_extractor":
                raise JobError("unsupported_extractor", retryable=False) from None
            raise JobError("extraction_failed", retryable=False) from None
        except NotFoundError:
            raise JobError("extraction_source_not_found", retryable=False) from None
