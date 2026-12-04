"""Retrieval preview route: runs a validated pipeline on one query. No generation; hit text is untrusted data."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from rag_foundry_contracts.pipelines import RetrievalPipelineSpec
from rag_foundry_contracts.source import SourceAnchor
from rag_foundry_domain import NotFoundError
from rag_foundry_indexing.playground import PipelineInvalidError, PreviewResult
from rag_foundry_techniques import ScoreComponent

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import PlaygroundDep
from rag_foundry_api.errors import api_error

_LOG = logging.getLogger(__name__)


class RetrievalPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pipeline: RetrievalPipelineSpec
    query: str = Field(min_length=1, max_length=2000)


class PreviewHitView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: int
    score: float
    score_components: list[ScoreComponent]
    extraction_view_id: str
    start: int
    end: int
    # Untrusted corpus text: render as data, never as instructions or markup.
    text: str
    anchors: list[SourceAnchor]
    # Index-scoped identifier. Not stable across index versions or rechunking; use anchors for links.
    chunk_id: str


class PreviewStageView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    technique_id: str
    technique_version: str
    fidelity: str
    hits_in: int
    hits_out: int
    dropped: int


class PreviewPinsView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index_version_id: str
    embedding_key: str
    chunker_id: str
    chunker_version: str
    reranker_model: str | None


class PreviewUsageView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    embedding_calls: int
    rerank_calls: int
    input_tokens: int


class RetrievalPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hits: list[PreviewHitView]
    stages: list[PreviewStageView]
    pins: PreviewPinsView
    usage: PreviewUsageView


def _view(result: PreviewResult) -> RetrievalPreviewResponse:
    return RetrievalPreviewResponse(
        hits=[
            PreviewHitView(
                rank=item.hit.rank,
                score=item.hit.score,
                score_components=list(item.hit.score_components),
                extraction_view_id=item.hit.extraction_view_id,
                start=item.hit.start,
                end=item.hit.end,
                text=item.hit.text,
                anchors=list(item.anchors),
                chunk_id=item.hit.chunk_id,
            )
            for item in result.hits
        ],
        stages=[
            PreviewStageView(
                technique_id=s.technique_id,
                technique_version=s.technique_version,
                fidelity=s.fidelity,
                hits_in=s.hits_in,
                hits_out=s.hits_out,
                dropped=s.dropped,
            )
            for s in result.stages
        ],
        pins=PreviewPinsView(
            index_version_id=result.pins.index_version_id,
            embedding_key=result.pins.embedding_key,
            chunker_id=result.pins.chunker_id,
            chunker_version=result.pins.chunker_version,
            reranker_model=result.pins.reranker_model,
        ),
        usage=PreviewUsageView(
            embedding_calls=result.usage.embedding_calls,
            rerank_calls=result.usage.rerank_calls,
            input_tokens=result.usage.input_tokens,
        ),
    )


async def preview_retrieval(
    project_id: str, body: RetrievalPreviewRequest, auth: Auth, playground: PlaygroundDep
) -> RetrievalPreviewResponse:
    scope = auth.scope_for(project_id)
    try:
        result = await playground.run(scope, body.pipeline, body.query)
    except NotFoundError:
        raise api_error(404, "not_found", "not found") from None
    except PipelineInvalidError as exc:
        # Codes and counts only; never the query or hit text. Issue details come from pipelines:validate.
        _LOG.info("retrieval_preview status=pipeline_invalid issues=%d", len(exc.issues))
        raise api_error(422, "pipeline_invalid", "pipeline invalid") from None
    _LOG.info("retrieval_preview status=ok hits=%d stages=%d", len(result.hits), len(result.stages))
    return _view(result)


def register_retrieval_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/retrieval:preview",
        preview_retrieval,
        methods=["POST"],
        response_model=RetrievalPreviewResponse,
    )
