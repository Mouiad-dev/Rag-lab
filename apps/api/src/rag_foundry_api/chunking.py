"""Offline chunking preview routes."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from rag_foundry_chunking._units import LabRegexTokenizer
from rag_foundry_chunking.structure import StructureParseError
from rag_foundry_domain import NotFoundError
from rag_foundry_techniques import ChunkInput, TechniqueUnavailableError
from rag_foundry_techniques.errors import UnknownTechniqueError
from rag_foundry_techniques.kinds import ChunkSpan, ParentedSpan

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import ChunkingRegistryDep, ExtractionDep
from rag_foundry_api.errors import api_error

_NOT_FOUND = (404, "not_found", "not found")
_TOO_MANY_CHUNKS = 5_000


class StrategyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    technique_id: str
    config: dict[str, Any]


class ChunkingPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    view_id: str
    strategies: list[StrategyRequest] = Field(min_length=1, max_length=4)


class PreviewChunk(BaseModel):
    start: int
    end: int
    token_count: int
    heading_path: tuple[str, ...] | None
    parent_id: str | None


class PreviewParent(BaseModel):
    id: str
    start: int
    end: int


class StrategyResult(BaseModel):
    label: str
    technique_id: str
    status: Literal["ok", "requires_models", "not_applicable", "too_many_chunks"]
    chunks: list[PreviewChunk]
    parents: list[PreviewParent]
    overlap_chars: int


class ChunkingPreviewResponse(BaseModel):
    strategies: list[StrategyResult]


def _config_message(exc: ValidationError) -> str:
    fields = ", ".join(sorted({".".join(str(part) for part in err["loc"]) or "config" for err in exc.errors()}))
    return f"invalid config: {fields}"


def _parents_for(
    instance: Any, doc: ChunkInput
) -> tuple[tuple[ChunkSpan, ...], dict[tuple[int, int], int], tuple[tuple[int, int], ...]]:
    if hasattr(instance, "chunk_hierarchy"):
        hierarchy = instance.chunk_hierarchy(doc)
        ordered = sorted(hierarchy.parents, key=lambda parent: (parent.start, parent.end))
        indexes = {(parent.start, parent.end): index for index, parent in enumerate(ordered)}
        spans = tuple(hierarchy.children)
        links = {}
        for span in spans:
            parent = hierarchy.parent_of(span)
            links[(span.start, span.end)] = indexes[(parent.start, parent.end)]
        pairs = tuple((parent.start, parent.end) for parent in ordered)
        return spans, links, pairs
    if hasattr(instance, "chunk_with_parents"):
        spans: tuple[ParentedSpan, ...] = instance.chunk_with_parents(doc)
        pairs = sorted({(span.parent_start, span.parent_end) for span in spans if span.parent_start is not None})
        indexes = {pair: index for index, pair in enumerate(pairs)}
        links = {
            (span.start, span.end): indexes[(span.parent_start, span.parent_end)]
            for span in spans
            if span.parent_start is not None and span.parent_end is not None
        }
        return spans, links, tuple(pairs)
    return tuple(instance.chunk(doc)), {}, ()


def _run_plugin(plugin: type, config: BaseModel, doc: ChunkInput) -> tuple[str, Any]:
    instance = plugin(config)
    spans, parent_indexes, parent_pairs = _parents_for(instance, doc)
    return "ok", (spans, parent_indexes, parent_pairs)


def _block_heading_path(blocks, start: int) -> tuple[str, ...] | None:
    for block in blocks:
        if block.start <= start < block.end:
            return block.section_path
    return None


def _result(
    strategy: StrategyRequest,
    doc: ChunkInput,
    outcome: tuple[str, Any] | None,
) -> StrategyResult:
    if outcome is None:
        return StrategyResult(
            label=strategy.label,
            technique_id=strategy.technique_id,
            status="requires_models",
            chunks=[],
            parents=[],
            overlap_chars=0,
        )
    status, value = outcome
    if status == "not_applicable":
        return StrategyResult(
            label=strategy.label,
            technique_id=strategy.technique_id,
            status="not_applicable",
            chunks=[],
            parents=[],
            overlap_chars=0,
        )
    spans, parent_indexes, parent_pairs = value
    if len(spans) > _TOO_MANY_CHUNKS:
        return StrategyResult(
            label=strategy.label,
            technique_id=strategy.technique_id,
            status="too_many_chunks",
            chunks=[],
            parents=[],
            overlap_chars=0,
        )
    parents = [
        PreviewParent(id=f"p{index + 1}", start=start, end=end) for index, (start, end) in enumerate(parent_pairs)
    ]
    token_count = LabRegexTokenizer().token_spans
    chunks = []
    previous_end = 0
    overlap_chars = 0
    for span in spans:
        parent_id = None
        if isinstance(span, ParentedSpan) and span.parent_start is not None and span.parent_end is not None:
            parent_id = f"p{parent_indexes[(span.start, span.end)] + 1}"
        elif (parent_index := parent_indexes.get((span.start, span.end))) is not None:
            parent_id = f"p{parent_index + 1}"
        chunks.append(
            PreviewChunk(
                start=span.start,
                end=span.end,
                token_count=len(token_count(doc.text[span.start : span.end])),
                heading_path=_block_heading_path(doc.blocks, span.start),
                parent_id=parent_id,
            )
        )
        overlap_chars += max(0, previous_end - span.start)
        previous_end = max(previous_end, span.end)
    return StrategyResult(
        label=strategy.label,
        technique_id=strategy.technique_id,
        status="ok",
        chunks=chunks,
        parents=parents,
        overlap_chars=overlap_chars,
    )


async def preview_chunking(
    project_id: str,
    request: ChunkingPreviewRequest,
    auth: Auth,
    extraction: ExtractionDep,
    registry: ChunkingRegistryDep,
) -> ChunkingPreviewResponse:
    scope = auth.scope_for(project_id)
    if extraction is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    if registry is None:
        raise api_error(503, "technique_registry_unavailable", "technique registry is not available")
    try:
        view = await extraction.get_view(scope, request.view_id)
    except (NotFoundError, ValueError):
        raise api_error(*_NOT_FOUND) from None
    if view.char_count > 2_000_000:
        raise api_error(413, "view_too_large", "view is too large")
    payload = await extraction.load_payload(scope, view)
    doc = ChunkInput(
        text=payload.canonical_text,
        blocks=tuple(
            {
                "block_id": block.block_id,
                "start": block.start,
                "end": block.end,
                "kind": block.kind,
                "section_path": block.section_path,
                "heading_level": block.heading_level,
                "page_index": block.page_index,
            }
            for block in payload.blocks
        ),
    )
    results = []
    for strategy in request.strategies:
        try:
            entry = registry.entry(strategy.technique_id)
            if entry.category != "chunking":
                raise UnknownTechniqueError(strategy.technique_id)
            plugin = registry.plugin(strategy.technique_id)
        except (UnknownTechniqueError, TechniqueUnavailableError):
            raise api_error(422, "unknown_strategy", "unknown chunking strategy") from None
        try:
            config = registry.validate_config(strategy.technique_id, strategy.config)
        except ValidationError as exc:
            raise api_error(422, "invalid_config", _config_message(exc)) from None
        try:
            outcome = await asyncio.to_thread(_run_plugin, plugin, config, doc)
        except TechniqueUnavailableError:
            outcome = None
        except StructureParseError:
            outcome = ("not_applicable", None)
        results.append(_result(strategy, doc, outcome))
    return ChunkingPreviewResponse(strategies=results)


def register_chunking_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/chunking:preview",
        preview_chunking,
        methods=["POST"],
        response_model=ChunkingPreviewResponse,
    )
