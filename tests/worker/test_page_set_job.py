import asyncio

import pytest
from pydantic import ValidationError
from rag_foundry_domain import NotFoundError, Scope
from rag_foundry_domain.errors import ExtractionError
from rag_foundry_jobs.page_sets import (
    PAGE_SET_JOB_TYPE,
    PageSetJobPayload,
    page_set_idempotency_key,
)
from rag_foundry_jobs.ports import JobError
from rag_foundry_worker.page_set_job import PageSetJobHandler

SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)


class Ctx:
    scope = SCOPE


class Service:
    def __init__(self, exc):
        self.exc = exc
        self.calls = []

    async def build(self, scope, view_id):
        self.calls.append((scope, view_id))
        if self.exc is not None:
            raise self.exc


def _run(exc):
    service = Service(exc)
    handler = PageSetJobHandler(lambda: service)
    asyncio.run(handler.run(Ctx(), PageSetJobPayload(view_id="v1")))
    return service


def test_contract():
    assert PAGE_SET_JOB_TYPE == "pdf_pages.build"
    assert page_set_idempotency_key("v1") == "pages:v1:pdf-charbox-v1"
    assert PageSetJobHandler.timeout_s == 600
    with pytest.raises(ValidationError):
        PageSetJobPayload(view_id="v1", extra="x")


def test_success_uses_context_scope():
    service = _run(None)
    assert service.calls == [(SCOPE, "v1")]


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (ExtractionError("geometry_view_mismatch"), "geometry_view_mismatch"),
        (ExtractionError("page_render_limit"), "page_render_limit"),
        (ExtractionError("unsupported_media"), "unsupported_media"),
        (ExtractionError("pdf_malformed"), "page_set_failed"),
        (ExtractionError("integrity_mismatch"), "page_set_failed"),
        (NotFoundError(), "page_set_source_not_found"),
    ],
)
def test_error_mapping_is_final(exc, code):
    with pytest.raises(JobError) as info:
        _run(exc)
    assert info.value.code == code
    assert info.value.retryable is False


def test_unexpected_error_propagates_for_retry():
    with pytest.raises(RuntimeError):
        _run(RuntimeError("boom"))
