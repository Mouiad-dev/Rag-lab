"""Project-scoped saved retrieval pipelines with immutable revisions (ADR-0028).

Save checks structure and that the index version is in scope; semantic checks stay in `pipelines:validate`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import FastAPI, Query, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from rag_foundry_contracts.pipelines import RetrievalPipelineSpec, canonical_json, spec_sha256
from rag_foundry_domain import NotFoundError, Scope
from rag_foundry_domain.pipelines import NewSavedPipeline, PipelineSummary, SavedPipeline

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import UowDep
from rag_foundry_api.errors import api_error

_NOT_FOUND = (404, "not_found", "not found")
_MAX_REVISION = 2**31 - 1


class PipelineSummaryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str
    revision: int
    created_by: str
    updated_by: str
    updated_at: datetime


class PipelineView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str
    revision: int
    spec: RetrievalPipelineSpec
    spec_sha256: str
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime


class PipelineCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    spec: RetrievalPipelineSpec


class PipelineUpdateRequest(PipelineCreateRequest):
    expected_revision: int


def _uuid_or_404(value: str) -> str:
    try:
        canonical = str(uuid.UUID(value))
    except ValueError:
        raise api_error(*_NOT_FOUND) from None
    if canonical != value:
        raise api_error(*_NOT_FOUND)
    return canonical


def _view(row: SavedPipeline) -> PipelineView:
    try:
        spec = RetrievalPipelineSpec.model_validate_json(row.spec_json)
    except ValidationError:
        raise api_error(500, "pipeline_corrupt", "stored pipeline is corrupt") from None
    return PipelineView(
        id=row.id,
        name=row.name,
        description=row.description,
        revision=row.revision,
        spec=spec,
        spec_sha256=row.spec_sha256,
        created_by=row.created_by,
        updated_by=row.updated_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _summary(row: PipelineSummary) -> PipelineSummaryView:
    return PipelineSummaryView(
        id=row.id,
        name=row.name,
        description=row.description,
        revision=row.revision,
        created_by=row.created_by,
        updated_by=row.updated_by,
        updated_at=row.updated_at,
    )


def _new(body: PipelineCreateRequest) -> NewSavedPipeline:
    try:
        return NewSavedPipeline(
            name=body.name,
            description=body.description,
            spec_json=canonical_json(body.spec),
            spec_schema_version=body.spec.schema_version,
            spec_sha256=spec_sha256(body.spec),
        )
    except ValueError:
        raise api_error(422, "validation_error", "request validation failed") from None


def _require_uow(uow: UowDep):
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return uow


async def list_saved_pipelines(
    project_id: str,
    auth: Auth,
    uow: UowDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[PipelineSummaryView]:
    scope: Scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    async with factory(read_only=True) as unit:
        rows = await unit.pipelines.list(scope, offset=offset, limit=limit)
    return [_summary(row) for row in rows]


async def create_saved_pipeline(project_id: str, body: PipelineCreateRequest, auth: Auth, uow: UowDep) -> PipelineView:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    new = _new(body)
    async with factory() as unit:
        try:
            await unit.indexes.get_index_version(scope, body.spec.index_version_id)
        except NotFoundError:
            raise api_error(*_NOT_FOUND) from None
        row = await unit.pipelines.create(scope, new, actor=auth.actor_id)
        await unit.commit()
    return _view(row)


async def get_saved_pipeline(project_id: str, pipeline_id: str, auth: Auth, uow: UowDep) -> PipelineView:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    pid = _uuid_or_404(pipeline_id)
    try:
        async with factory(read_only=True) as unit:
            row = await unit.pipelines.get(scope, pid)
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    return _view(row)


async def get_saved_pipeline_revision(
    project_id: str, pipeline_id: str, revision: int, auth: Auth, uow: UowDep
) -> PipelineView:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    pid = _uuid_or_404(pipeline_id)
    if not 1 <= revision <= _MAX_REVISION:
        raise api_error(*_NOT_FOUND)
    try:
        async with factory(read_only=True) as unit:
            row = await unit.pipelines.get_revision(scope, pid, revision)
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    return _view(row)


async def update_saved_pipeline(
    project_id: str, pipeline_id: str, body: PipelineUpdateRequest, auth: Auth, uow: UowDep
) -> PipelineView:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    pid = _uuid_or_404(pipeline_id)
    new = _new(body)
    if not 0 <= body.expected_revision <= _MAX_REVISION:
        raise api_error(409, "revision_conflict", "revision conflict")
    try:
        async with factory() as unit:
            await unit.indexes.get_index_version(scope, body.spec.index_version_id)
            row = await unit.pipelines.add_revision(
                scope, pid, new, expected_revision=body.expected_revision, actor=auth.actor_id
            )
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    return _view(row)


async def delete_saved_pipeline(project_id: str, pipeline_id: str, auth: Auth, uow: UowDep) -> Response:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    pid = _uuid_or_404(pipeline_id)
    try:
        async with factory() as unit:
            await unit.pipelines.delete(scope, pid)
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    return Response(status_code=204)


def register_saved_pipeline_routes(app: FastAPI) -> None:
    base = "/api/v1/projects/{project_id}/pipelines"
    app.add_api_route(base, list_saved_pipelines, methods=["GET"], response_model=list[PipelineSummaryView])
    app.add_api_route(
        base,
        create_saved_pipeline,
        methods=["POST"],
        status_code=201,
        response_model=PipelineView,
    )
    app.add_api_route(base + "/{pipeline_id}", get_saved_pipeline, methods=["GET"], response_model=PipelineView)
    app.add_api_route(
        base + "/{pipeline_id}/revisions/{revision}",
        get_saved_pipeline_revision,
        methods=["GET"],
        response_model=PipelineView,
    )
    app.add_api_route(base + "/{pipeline_id}", update_saved_pipeline, methods=["PUT"], response_model=PipelineView)
    app.add_api_route(base + "/{pipeline_id}", delete_saved_pipeline, methods=["DELETE"], status_code=204)
