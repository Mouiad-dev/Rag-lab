"""Durable handler for building the page set (PNGs and geometry) of one PDF extraction view."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rag_foundry_domain import NotFoundError, ObjectStore
from rag_foundry_domain.errors import ExtractionError
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_ingestion.page_sets import PageSetService
from rag_foundry_jobs.page_sets import PageSetJobPayload
from rag_foundry_jobs.ports import JobContext, JobError

_MAPPED = {"geometry_view_mismatch", "page_render_limit", "unsupported_media"}


def build_page_set_service(store: ObjectStore, uow: UnitOfWorkFactory) -> PageSetService:
    return PageSetService(store, uow)


class PageSetJobHandler:
    payload_model = PageSetJobPayload
    needs_sandbox = None
    timeout_s = 600

    def __init__(self, service_factory: Callable[[], Any]) -> None:
        self._service_factory = service_factory

    async def run(self, ctx: JobContext, payload: PageSetJobPayload) -> None:
        try:
            service = self._service_factory()
            await service.build(ctx.scope, payload.view_id)
        except ExtractionError as exc:
            if exc.code in _MAPPED:
                raise JobError(exc.code, retryable=False) from None
            raise JobError("page_set_failed", retryable=False) from None
        except NotFoundError:
            raise JobError("page_set_source_not_found", retryable=False) from None
