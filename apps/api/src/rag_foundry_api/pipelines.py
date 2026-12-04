"""Index version listing and retrieval pipeline validation routes. Neither route calls a model."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import FastAPI, Query
from pydantic import BaseModel, ConfigDict
from rag_foundry_contracts.pipelines import RetrievalPipelineSpec
from rag_foundry_domain import NotFoundError, Scope
from rag_foundry_indexing.playground import validate_pipeline

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import EmbeddingProfileDep, FullTextDep, IndexingDep, RerankerAvailableDep, UowDep
from rag_foundry_api.errors import api_error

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


def register_pipeline_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/index-versions",
        list_index_versions,
        methods=["GET"],
        response_model=list[IndexVersionView],
    )
    app.add_api_route(
        "/api/v1/projects/{project_id}/pipelines:validate",
        validate_retrieval_pipeline,
        methods=["POST"],
        response_model=PipelineValidationResponse,
    )
