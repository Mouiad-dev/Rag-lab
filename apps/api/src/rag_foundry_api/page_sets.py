"""PDF page set routes (ADR-0031): queue a build on request, list pages, serve one page PNG, anchor regions.

Imports only the page set read side and the pure `page_regions` module: PDFium is never loaded in the API process.
Errors and logs carry codes only, never document text.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import FastAPI, Path
from fastapi.responses import Response
from pydantic import BaseModel
from rag_foundry_contracts import (
    AnchorRegionResult,
    AnchorRegionsRequest,
    AnchorRegionsResponse,
    PageView,
    Precision,
    RegionReason,
    ResolutionStatus,
    SourceAnchor,
)
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.errors import ExtractionError, ObjectStoreError
from rag_foundry_domain.page_sets import PageSet
from rag_foundry_ingestion.page_regions import GEOMETRY_SCHEME, PageGeometry, regions_for
from rag_foundry_jobs.models import JobSpec, RetryPolicy
from rag_foundry_jobs.page_sets import PAGE_SET_JOB_TYPE, PageSetJobPayload, page_set_idempotency_key
from rag_foundry_jobs.ports import JobError

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import AnchorsDep, JobsDep, PageSetsDep, SettingsDep
from rag_foundry_api.errors import api_error
from rag_foundry_api.views import JobAccepted

_IMAGE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
    "Content-Security-Policy": "default-src 'none'",
}


def _not_found():
    return api_error(404, "not_found", "not found")


def _available(value):
    if value is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return value


class PageInfo(BaseModel):
    page_index: int
    width_px: int
    height_px: int
    has_geometry: bool


class PageList(BaseModel):
    page_count: int
    pages: list[PageInfo]


async def _find(service, scope, view_id: str) -> PageSet | None:
    try:
        return await service.find(scope, view_id)
    except NotFoundError:
        raise _not_found() from None


async def enqueue_page_set(
    project_id: str, view_id: str, auth: Auth, page_sets: PageSetsDep, jobs: JobsDep, settings: SettingsDep
) -> JobAccepted:
    scope = auth.scope_for(project_id)
    if settings.job_engine != "postgres":
        raise api_error(503, "engine_unavailable", "job engine is unavailable")
    service = _available(page_sets)
    jobs = _available(jobs)
    try:
        await service.ensure_pdf(scope, view_id)  # in scope and a PDF view; no PDFium
        spec = JobSpec(
            job_type=PAGE_SET_JOB_TYPE,
            scope=scope,
            payload=PageSetJobPayload(view_id=view_id).model_dump(),
            idempotency_key=page_set_idempotency_key(view_id),
            run_at=datetime.now(UTC),
            retry=RetryPolicy(),
        )
        record = await jobs.enqueue(spec)
    except NotFoundError:
        raise _not_found() from None
    except ExtractionError as exc:
        if exc.code == "unsupported_media":
            raise api_error(422, "unsupported_media", "page sets exist only for PDF views") from None
        raise api_error(422, "page_set_invalid", "job request is invalid") from None
    except JobError as exc:
        if exc.code in {"job_not_found", "scope_denied", "job_scope_mismatch"}:
            raise _not_found() from None
        if exc.code == "engine_unavailable":
            raise api_error(503, exc.code, "job engine is unavailable") from None
        if exc.code in {"job_store_unavailable", "database_url_missing"}:
            raise api_error(503, "storage_unavailable", "storage is unavailable") from None
        raise api_error(422, exc.code, "job request is invalid") from None
    return JobAccepted(job_id=record.job_id, status=record.status)


async def list_pages(project_id: str, view_id: str, auth: Auth, page_sets: PageSetsDep) -> PageList:
    scope = auth.scope_for(project_id)
    service = _available(page_sets)
    if await _find(service, scope, view_id) is None:
        raise api_error(404, "no_page_set", "no page set for this view")
    try:
        manifest = await service.load_manifest(scope, view_id)
    except NotFoundError:
        raise _not_found() from None
    except (ExtractionError, ObjectStoreError):
        raise api_error(500, "integrity_error", "page set failed verification") from None
    return PageList(
        page_count=len(manifest["pages"]),
        pages=[
            PageInfo(
                page_index=p["page_index"],
                width_px=p["width_px"],
                height_px=p["height_px"],
                has_geometry=bool(p["has_geometry"]),
            )
            for p in manifest["pages"]
        ],
    )


async def get_page_image(
    project_id: str, view_id: str, auth: Auth, page_sets: PageSetsDep, page_index: int = Path(ge=0)
) -> Response:
    scope = auth.scope_for(project_id)
    service = _available(page_sets)
    if await _find(service, scope, view_id) is None:
        raise api_error(404, "no_page_set", "no page set for this view")
    try:
        png = await service.load_png(scope, view_id, page_index)
    except NotFoundError:
        raise _not_found() from None
    except (ExtractionError, ObjectStoreError):
        raise api_error(500, "integrity_error", "page set failed verification") from None
    return Response(content=png, media_type="image/png", headers=_IMAGE_HEADERS)


def _page_view(geom: PageGeometry) -> PageView:
    return PageView(
        rotation=geom.rotation,
        bbox_pt=geom.bbox_pt,
        width_pt=geom.width_pt,
        height_pt=geom.height_pt,
        geometry_scheme=GEOMETRY_SCHEME,
    )


def _unavailable(anchor_id: str, status: ResolutionStatus, reason: RegionReason) -> AnchorRegionResult:
    return AnchorRegionResult(
        anchor_id=anchor_id, resolution_status=status, reason=reason, precision=Precision.UNAVAILABLE
    )


async def _regions_for_anchor(service, scope, anchor: SourceAnchor, page_index: int, cache: dict) -> AnchorRegionResult:
    view_id = anchor.source.extraction_view_id
    exact = ResolutionStatus.EXACT
    if view_id not in cache:
        try:
            cache[view_id] = await service.find(scope, view_id)
        except NotFoundError:
            cache[view_id] = False
    page_set = cache[view_id]
    if page_set is False:
        return _unavailable(anchor.anchor_id, exact, RegionReason.NOT_FOUND)
    if page_set is None:
        return _unavailable(anchor.anchor_id, exact, RegionReason.NO_PAGE_SET)

    def page_only(reason: RegionReason) -> AnchorRegionResult:
        return AnchorRegionResult(
            anchor_id=anchor.anchor_id,
            resolution_status=exact,
            reason=reason,
            precision=Precision.PAGE_ONLY,
            page_index=page_index,
        )

    key = (view_id, page_index)
    if key not in cache:
        try:
            cache[key] = await service.load_geometry_and_text(scope, view_id, page_index)
        except NotFoundError:
            cache[key] = None
        except (ExtractionError, ObjectStoreError):
            cache[key] = False
    loaded = cache[key]
    if loaded is False:
        return _unavailable(anchor.anchor_id, exact, RegionReason.INTEGRITY_ERROR)
    if loaded is None:
        return page_only(RegionReason.NO_GEOMETRY)
    geom, block_text = loaded
    if geom.block_id != anchor.block_id or anchor.text_range is None:
        return page_only(RegionReason.PAGE_MISMATCH)
    try:
        result = regions_for(geom, block_text, anchor.text_range.start, anchor.text_range.end)
    except (ExtractionError, ValueError):
        return _unavailable(anchor.anchor_id, exact, RegionReason.INTEGRITY_ERROR)
    reason = RegionReason(result.reason) if result.reason is not None else None
    if result.precision is Precision.PAGE_ONLY or not result.regions:
        return page_only(reason or RegionReason.NO_CHAR_BOXES)
    return AnchorRegionResult(
        anchor_id=anchor.anchor_id,
        resolution_status=exact,
        reason=reason,
        precision=result.precision,
        page_index=page_index,
        regions=result.regions,
        page_view=_page_view(geom),
    )


async def anchor_regions(
    project_id: str, body: AnchorRegionsRequest, auth: Auth, anchors: AnchorsDep, page_sets: PageSetsDep
) -> AnchorRegionsResponse:
    scope = auth.scope_for(project_id)
    resolver = _available(anchors)
    service = _available(page_sets)
    resolutions = await resolver.resolve(scope, body.anchors)
    cache: dict = {}
    results: list[AnchorRegionResult] = []
    for anchor, res in zip(body.anchors, resolutions, strict=True):
        if res.status is not ResolutionStatus.EXACT:
            assert res.reason is not None
            results.append(_unavailable(anchor.anchor_id, res.status, RegionReason(res.reason.value)))
        elif res.page_index is None:
            results.append(_unavailable(anchor.anchor_id, res.status, RegionReason.NOT_PDF))
        else:
            results.append(await _regions_for_anchor(service, scope, anchor, res.page_index, cache))
    return AnchorRegionsResponse(results=results)


def register_page_set_routes(app: FastAPI) -> None:
    prefix = "/api/v1/projects/{project_id}"
    app.add_api_route(
        prefix + "/views/{view_id}/pages",
        enqueue_page_set,
        methods=["POST"],
        status_code=202,
        response_model=JobAccepted,
    )
    app.add_api_route(prefix + "/views/{view_id}/pages", list_pages, methods=["GET"], response_model=PageList)
    app.add_api_route(
        prefix + "/views/{view_id}/pages/{page_index}/image",
        get_page_image,
        methods=["GET"],
        response_class=Response,
        responses={200: {"content": {"image/png": {}}}},
    )
    app.add_api_route(
        prefix + "/anchors:regions", anchor_regions, methods=["POST"], response_model=AnchorRegionsResponse
    )
