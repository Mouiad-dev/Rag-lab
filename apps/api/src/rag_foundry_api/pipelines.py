"""Index version listing and retrieval pipeline validation routes. Neither route calls a model."""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from rag_foundry_contracts.pipelines import RetrievalPipelineSpec
from rag_foundry_domain import NotFoundError, Scope
from rag_foundry_domain.controls import StoredControl, check_chunk_pair, resolve_controls
from rag_foundry_domain.indexing import IndexState, embedding_key_for
from rag_foundry_domain.settings_store import RuntimeSettingsService
from rag_foundry_domain.uow import UnitOfWork
from rag_foundry_indexing.playground import validate_pipeline
from rag_foundry_jobs.index_build import (
    INDEX_BUILD_JOB_TYPE,
    MAX_INDEX_VIEWS,
    index_build_idempotency_key,
    index_views_idempotency_key,
)
from rag_foundry_jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_jobs.ports import JobError

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import (
    EmbeddingProfileDep,
    FullTextDep,
    IndexingDep,
    JobsDep,
    RerankerAvailableDep,
    RuntimeDep,
    SettingsDep,
    UowDep,
)
from rag_foundry_api.errors import api_error
from rag_foundry_api.views import JobAccepted

_NOT_FOUND = (404, "not_found", "not found")


class IndexVersionView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    state: str
    chunk_count: int
    created_at: datetime
    ready_at: datetime | None
    chunker_id: str
    chunker_version: str
    embedding_provider: str
    embedding_model: str
    embedding_dim: int
    embedding_key: str
    extraction_view_count: int


class PipelineIssueView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    stage: str
    technique_id: str
    fields: list[str]


class PipelineValidationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: bool
    issues: list[PipelineIssueView]


async def list_index_versions(
    project_id: str,
    auth: Auth,
    uow: UowDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[IndexVersionView]:
    scope: Scope = auth.scope_for(project_id)
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    async with uow(read_only=True) as unit:
        rows = await unit.indexes.list_index_versions(scope, offset=offset, limit=limit)
    return [
        IndexVersionView(
            id=row.id,
            state=row.state.value,
            chunk_count=row.chunk_count,
            created_at=row.created_at,
            ready_at=row.ready_at,
            chunker_id=row.chunker_id,
            chunker_version=row.chunker_version,
            embedding_provider=row.embedding_provider,
            embedding_model=row.embedding_model,
            embedding_dim=row.embedding_dim,
            embedding_key=row.embedding_key,
            extraction_view_count=len(row.extraction_view_ids),
        )
        for row in rows
    ]


async def validate_retrieval_pipeline(
    project_id: str,
    spec: RetrievalPipelineSpec,
    auth: Auth,
    uow: UowDep,
    indexing: IndexingDep,
    full_text_available: FullTextDep,
    embedding_profile: EmbeddingProfileDep,
    reranker_available: RerankerAvailableDep,
) -> PipelineValidationResponse:
    scope = auth.scope_for(project_id)
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    if indexing is None:
        raise api_error(503, "technique_registry_unavailable", "technique registry is not available")
    try:
        async with uow(read_only=True) as unit:
            version = await unit.indexes.get_index_version(scope, spec.index_version_id)
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    issues = validate_pipeline(
        spec,
        version=version,
        catalogue=indexing.catalogue,
        registry=indexing.registry,
        embedding_profile=embedding_profile,
        full_text_available=full_text_available,
        reranker_available=reranker_available,
    )
    views = [
        PipelineIssueView(code=i.code, stage=i.stage, technique_id=i.technique_id, fields=list(i.fields))
        for i in issues
    ]
    return PipelineValidationResponse(valid=not views, issues=views)


def _require_index_admin(auth: Auth, settings: SettingsDep, uow: UowDep, jobs: JobsDep) -> None:
    if "admin" not in auth.roles:
        raise api_error(403, "forbidden", "admin role required")
    if settings.job_engine != "postgres":
        raise api_error(503, "engine_unavailable", "job engine is unavailable")
    if uow is None or jobs is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")


async def _chunk_pair(unit: UnitOfWork, scope: Scope, runtime: RuntimeDep) -> tuple[int, int]:
    """The project's effective piece size and overlap. Raises ControlsError when they do not fit together."""
    stored = await unit.controls.project_values(scope)
    indexing = await RuntimeSettingsService(runtime[0], file_keys=runtime[1], repo=unit.settings).indexing(scope)
    eff = resolve_controls([StoredControl(c.control_id, c.value, c.locked) for c in stored], [])
    size_value, overlap_value = eff.items["piece_size"].value, eff.items["piece_overlap"].value
    size = int(size_value) if size_value is not None else indexing.c05_chunk_size
    overlap = int(overlap_value) if overlap_value is not None else indexing.c05_chunk_overlap
    check_chunk_pair(size, overlap)
    return size, overlap


def _job_api_error(exc: JobError) -> HTTPException:
    if exc.code in {"job_not_found", "scope_denied", "job_scope_mismatch"}:
        return api_error(*_NOT_FOUND)
    if exc.code == "engine_unavailable":
        return api_error(503, exc.code, "job engine is unavailable")
    if exc.code in {"job_store_unavailable", "database_url_missing"}:
        return api_error(503, "storage_unavailable", "storage is unavailable")
    return api_error(422, exc.code, "job request is invalid")


async def rebuild_index_version(
    project_id: str,
    index_version_id: str,
    auth: Auth,
    uow: UowDep,
    jobs: JobsDep,
    settings: SettingsDep,
    runtime: RuntimeDep,
) -> JobAccepted:
    """Enqueue an index.build job with the project's effective chunk pair (ADR-0037 D11). No model call here."""
    scope: Scope = auth.scope_for(project_id)
    _require_index_admin(auth, settings, uow, jobs)
    try:
        async with uow(read_only=True) as unit:
            source = await unit.indexes.get_index_version(scope, index_version_id)
            if source.state is not IndexState.READY:
                raise api_error(409, "not_ready", "index version is not ready")
            size, overlap = await _chunk_pair(unit, scope, runtime)
        spec = JobSpec(
            job_type=INDEX_BUILD_JOB_TYPE,
            scope=scope,
            payload={"source_index_version_id": source.id, "chunk_size": size, "chunk_overlap": overlap},
            idempotency_key=index_build_idempotency_key(source.id, size, overlap),
            run_at=datetime.now(UTC),
            retry=RetryPolicy(),
        )
        record = await jobs.enqueue(spec)
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    except JobError as exc:
        raise _job_api_error(exc) from None
    return JobAccepted(job_id=record.job_id, status=record.status)


async def _is_newest_index(
    uow: UowDep, scope: Scope, view_ids: tuple[str, ...], embedding_key: str, size: int, overlap: int
) -> bool:
    """True when the index that questions use now already has these views, piece settings and model."""
    async with uow(read_only=True) as unit:
        ready = (await unit.indexes.index_status(scope, building_since=datetime.now(UTC))).ready
        if ready is None:
            return False
        version = await unit.indexes.get_index_version(scope, ready.id)
    config = json.loads(version.chunker_config_json)
    return (version.extraction_view_ids, version.embedding_key, version.chunker_id) == (
        view_ids,
        embedding_key,
        "C05",
    ) and (config.get("chunk_size"), config.get("chunk_overlap")) == (size, overlap)


async def index_project_files(
    project_id: str,
    auth: Auth,
    uow: UowDep,
    jobs: JobsDep,
    settings: SettingsDep,
    runtime: RuntimeDep,
    embedding_profile: EmbeddingProfileDep,
) -> JobAccepted:
    """Enqueue an index.build job for the newest view of every read file (ADR-0037 D11). No model call here."""
    scope: Scope = auth.scope_for(project_id)
    _require_index_admin(auth, settings, uow, jobs)
    async with uow(read_only=True) as unit:
        view_ids = await unit.extractions.latest_view_ids(scope, limit=MAX_INDEX_VIEWS + 1)
        if not view_ids:
            raise api_error(409, "nothing_to_index", "no file has been read yet")
        if len(view_ids) > MAX_INDEX_VIEWS:
            raise api_error(422, "too_many_views", "too many files for one index")
        size, overlap = await _chunk_pair(unit, scope, runtime)
    embedding_key = embedding_key_for(
        embedding_profile.provider, embedding_profile.model, embedding_profile.capabilities.embedding_dim or 0
    )
    try:
        # A repeated request gets the same job. The next sequence number is used only when the earlier job
        # failed, was cancelled, or its index is no longer the newest one (for example after new settings).
        for sequence in itertools.count():
            record = await jobs.enqueue(
                JobSpec(
                    job_type=INDEX_BUILD_JOB_TYPE,
                    scope=scope,
                    payload={"extraction_view_ids": list(view_ids), "chunk_size": size, "chunk_overlap": overlap},
                    idempotency_key=index_views_idempotency_key(view_ids, embedding_key, size, overlap, sequence),
                    run_at=datetime.now(UTC),
                    retry=RetryPolicy(),
                )
            )
            if record.status in (JobStatus.FAILED, JobStatus.CANCELLED):
                continue
            if record.status is JobStatus.SUCCEEDED and not await _is_newest_index(
                uow, scope, view_ids, embedding_key, size, overlap
            ):
                continue
            break
    except JobError as exc:
        raise _job_api_error(exc) from None
    return JobAccepted(job_id=record.job_id, status=record.status)


def register_pipeline_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/index-versions",
        list_index_versions,
        methods=["GET"],
        response_model=list[IndexVersionView],
    )
    app.add_api_route(
        "/api/v1/projects/{project_id}/index-versions",
        index_project_files,
        methods=["POST"],
        status_code=202,
        response_model=JobAccepted,
    )
    app.add_api_route(
        "/api/v1/projects/{project_id}/pipelines:validate",
        validate_retrieval_pipeline,
        methods=["POST"],
        response_model=PipelineValidationResponse,
    )
    app.add_api_route(
        "/api/v1/projects/{project_id}/index-versions/{index_version_id}:rebuild",
        rebuild_index_version,
        methods=["POST"],
        status_code=202,
        response_model=JobAccepted,
    )
