"""Extraction job and immutable view routes."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, Query
from pydantic import BaseModel
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.extraction import ExtractionView
from rag_foundry_jobs.extraction import EXTRACTION_JOB_TYPE, extraction_idempotency_key
from rag_foundry_jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_jobs.ports import JobError

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import ExtractionDep, IntakeDep, JobsDep, SettingsDep
from rag_foundry_api.errors import api_error

_NOT_FOUND = (404, "not_found", "not found")


def _not_found():
    raise api_error(*_NOT_FOUND)


def _available(value, code="storage_unavailable"):
    if value is None:
        raise api_error(503, code, "storage is not configured")
    return value


class JobAccepted(BaseModel):
    job_id: str
    status: JobStatus


class JobStatusResponse(BaseModel):
    job_id: str
    status: JobStatus
    attempt: int
    error_code: str | None
    created_at: datetime
    updated_at: datetime


class JobListView(BaseModel):
    job_id: str
    job_type: str
    status: JobStatus
    attempt: int
    error_code: str | None
    created_at: datetime
    updated_at: datetime


class ViewSummary(BaseModel):
    id: str
    document_id: str
    document_version_id: str
    extractor: str
    extractor_version: str
    profile_id: str
    unicode_version: str
    canonical_sha256: str
    char_count: int
    block_count: int
    page_count: int | None
    warnings: tuple[str, ...]
    created_at: datetime


class ViewBlock(BaseModel):
    block_id: str
    kind: str
    start: int
    end: int
    page_index: int | None
    section_path: tuple[str, ...]
    ordinal: int
    heading_level: int | None


class ViewDetail(ViewSummary):
    canonical_text: str
    blocks: list[ViewBlock]


def _summary(view: ExtractionView) -> ViewSummary:
    return ViewSummary(
        id=view.id,
        document_id=view.document_id,
        document_version_id=view.document_version_id,
        extractor=view.extractor,
        extractor_version=view.extractor_version,
        profile_id=view.profile_id,
        unicode_version=view.unicode_version,
        canonical_sha256=view.canonical_sha256,
        char_count=view.char_count,
        block_count=view.block_count,
        page_count=view.page_count,
        warnings=view.warnings,
        created_at=view.created_at,
    )


async def enqueue_extraction(
    project_id: str,
    document_id: str,
    version_id: str,
    auth: Auth,
    intake: IntakeDep,
    jobs: JobsDep,
    settings: SettingsDep,
) -> JobAccepted:
    scope = auth.scope_for(project_id)
    if settings.job_engine != "postgres":
        raise api_error(503, "engine_unavailable", "job engine is unavailable")
    intake = _available(intake)
    jobs = _available(jobs)
    try:
        await intake.get_version(scope, document_id, version_id)
        spec = JobSpec(
            job_type=EXTRACTION_JOB_TYPE,
            scope=scope,
            payload={"document_id": document_id, "version_id": version_id},
            idempotency_key=extraction_idempotency_key(document_id, version_id),
            run_at=datetime.now(UTC),
            retry=RetryPolicy(),
        )
        record = await jobs.enqueue(spec)
    except NotFoundError:
        _not_found()
    except JobError as exc:
        if exc.code in {"job_not_found", "scope_denied", "job_scope_mismatch"}:
            _not_found()
        if exc.code == "engine_unavailable":
            raise api_error(503, exc.code, "job engine is unavailable") from None
        if exc.code in {"job_store_unavailable", "database_url_missing"}:
            raise api_error(503, "storage_unavailable", "storage is unavailable") from None
        raise api_error(422, exc.code, "job request is invalid") from None
    return JobAccepted(job_id=record.job_id, status=record.status)


async def get_job(project_id: str, job_id: str, auth: Auth, jobs: JobsDep, settings: SettingsDep) -> JobStatusResponse:
    scope = auth.scope_for(project_id)
    if settings.job_engine != "postgres":
        raise api_error(503, "engine_unavailable", "job engine is unavailable")
    jobs = _available(jobs)
    try:
        record = await jobs.get(job_id, scope)
    except JobError as exc:
        if exc.code in {"job_not_found", "scope_denied", "job_scope_mismatch"}:
            _not_found()
        raise api_error(503, "storage_unavailable", "job store is unavailable") from None
    return JobStatusResponse(
        job_id=record.job_id,
        status=record.status,
        attempt=record.attempt,
        error_code=record.last_error_code,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _job_status(record) -> JobStatusResponse:
    return JobStatusResponse(
        job_id=record.job_id,
        status=record.status,
        attempt=record.attempt,
        error_code=record.last_error_code,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


async def list_jobs(
    project_id: str,
    auth: Auth,
    jobs: JobsDep,
    settings: SettingsDep,
    limit: int = Query(50, ge=1, le=100),
    before: datetime | None = None,
    before_id: uuid.UUID | None = None,
) -> list[JobListView]:
    scope = auth.scope_for(project_id)
    if settings.job_engine != "postgres":
        raise api_error(503, "engine_unavailable", "job engine is unavailable")
    if before is not None and (before.tzinfo is None or before.utcoffset() != timedelta(0)):
        raise api_error(422, "validation_error", "before must be a UTC timestamp")
    if before_id is not None and before is None:
        raise api_error(422, "validation_error", "before_id requires before")
    jobs = _available(jobs)
    try:
        items = await jobs.list(
            scope, limit=limit, before=before, before_id=None if before_id is None else str(before_id)
        )
    except JobError:
        raise api_error(503, "storage_unavailable", "job store is unavailable") from None
    return [
        JobListView(
            job_id=i.record.job_id,
            job_type=i.job_type,
            status=i.record.status,
            attempt=i.record.attempt,
            error_code=i.record.last_error_code,
            created_at=i.record.created_at,
            updated_at=i.record.updated_at,
        )
        for i in items
    ]


async def cancel_job(
    project_id: str, job_id: str, auth: Auth, jobs: JobsDep, settings: SettingsDep
) -> JobStatusResponse:
    scope = auth.scope_for(project_id)
    if settings.job_engine != "postgres":
        raise api_error(503, "engine_unavailable", "job engine is unavailable")
    jobs = _available(jobs)
    try:
        record = await jobs.cancel(job_id, scope)
    except JobError as exc:
        if exc.code in {"job_not_found", "scope_denied", "job_scope_mismatch"}:
            _not_found()
        raise api_error(503, "storage_unavailable", "job store is unavailable") from None
    return _job_status(record)


async def list_views(project_id: str, version_id: str, auth: Auth, extraction: ExtractionDep) -> list[ViewSummary]:
    scope = auth.scope_for(project_id)
    extraction = _available(extraction)
    try:
        views = await extraction.list_views(scope, version_id)
    except (NotFoundError, ValueError):
        _not_found()
    return [_summary(view) for view in views]


async def get_view(project_id: str, view_id: str, auth: Auth, extraction: ExtractionDep) -> ViewDetail:
    scope = auth.scope_for(project_id)
    extraction = _available(extraction)
    try:
        view = await extraction.get_view(scope, view_id)
    except (NotFoundError, ValueError):
        _not_found()
    if view.char_count > 2_000_000:
        raise api_error(413, "view_too_large", "view is too large")
    payload = await extraction.load_payload(scope, view)
    return ViewDetail(
        **_summary(view).model_dump(),
        canonical_text=payload.canonical_text,
        blocks=[ViewBlock(**block.model_dump()) for block in payload.blocks],
    )


def register_view_routes(app: FastAPI) -> None:
    prefix = "/api/v1/projects/{project_id}"
    app.add_api_route(
        prefix + "/documents/{document_id}/versions/{version_id}/extractions",
        enqueue_extraction,
        methods=["POST"],
        status_code=202,
        response_model=JobAccepted,
    )
    app.add_api_route(prefix + "/jobs/{job_id}", get_job, methods=["GET"], response_model=JobStatusResponse)
    app.add_api_route(prefix + "/jobs", list_jobs, methods=["GET"], response_model=list[JobListView])
    app.add_api_route(prefix + "/jobs/{job_id}/cancel", cancel_job, methods=["POST"], response_model=JobStatusResponse)
    app.add_api_route(
        prefix + "/versions/{version_id}/views", list_views, methods=["GET"], response_model=list[ViewSummary]
    )
    app.add_api_route(prefix + "/views/{view_id}", get_view, methods=["GET"], response_model=ViewDetail)
