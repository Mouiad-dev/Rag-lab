"""Retrieval pipeline validation for the playground. Pure checks: no provider call, no chunk read."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ValidationError
from rag_foundry_contracts.pipelines import RetrievalPipelineSpec, StageRef
from rag_foundry_domain.indexing import IndexState, IndexVersion, embedding_key_for
from rag_foundry_providers.capabilities import ModelProfile
from rag_foundry_techniques.catalogue import Catalogue
from rag_foundry_techniques.registry import TechniqueRegistry

from rag_foundry_indexing.bm25 import BM25Config

PLAYGROUND_RETRIEVERS = ("R02", "R03", "R04", "R06")
PLAYGROUND_SELECTORS = ("R09", "R10")
PLAYGROUND_RERANKERS = ("R19",)

_MAX_FIELDS = 20


@dataclass(frozen=True)
class PipelineIssue:
    code: str
    stage: str
    technique_id: str
    fields: tuple[str, ...] = ()


def _field_names(exc: ValidationError, model: type[BaseModel]) -> tuple[str, ...]:
    """Declared field names only. Caller-supplied keys, nested keys and indices never appear."""
    declared = model.model_fields
    names: set[str] = set()
    for err in exc.errors():
        loc = err["loc"]
        first = loc[0] if loc else None
        if err["type"] != "extra_forbidden" and isinstance(first, str) and first in declared:
            names.add(first)
        else:
            names.add("unknown_field")
    return tuple(sorted(names))[:_MAX_FIELDS]


def _slot_issue(
    stage: str,
    ref: StageRef,
    slot_kind: str,
    allowed: tuple[str, ...],
    catalogue: Catalogue,
    registry: TechniqueRegistry,
) -> PipelineIssue | None:
    tid = ref.technique_id
    if tid not in catalogue:
        return PipelineIssue("unknown_technique", stage, tid)
    registered = tid in registry.registered_ids()
    if slot_kind not in catalogue.kinds_for(tid) or (
        registered and registry.plugin(tid).manifest.kind.value != slot_kind
    ):
        return PipelineIssue("wrong_stage", stage, tid)
    if not registered:
        return PipelineIssue("technique_unavailable", stage, tid)
    if tid not in allowed:
        return PipelineIssue("not_in_playground", stage, tid)
    return None


def validate_pipeline(
    spec: RetrievalPipelineSpec,
    *,
    version: IndexVersion,
    catalogue: Catalogue,
    registry: TechniqueRegistry,
    embedding_profile: ModelProfile,
    full_text_available: bool,
    reranker_available: bool,
) -> tuple[PipelineIssue, ...]:
    issues: list[PipelineIssue] = []

    def slot(stage: str, ref: StageRef, kind: str, allowed: tuple[str, ...]):
        """Return the validated config model, or None after recording the issue."""
        problem = _slot_issue(stage, ref, kind, allowed, catalogue, registry)
        if problem is not None:
            issues.append(problem)
            return None
        try:
            return registry.validate_config(ref.technique_id, ref.config)
        except ValidationError as exc:
            issues.append(
                PipelineIssue(
                    "invalid_config",
                    stage,
                    ref.technique_id,
                    _field_names(exc, registry.plugin(ref.technique_id).manifest.config_model),
                )
            )
            return None

    retriever_config = slot("retriever", spec.retriever, "retriever", PLAYGROUND_RETRIEVERS)

    seen: set[str] = set()
    for index, ref in enumerate(spec.selectors):
        stage = f"selectors[{index}]"
        tid = ref.technique_id
        if tid not in catalogue:
            issues.append(PipelineIssue("unknown_technique", stage, tid))
            continue
        if tid not in PLAYGROUND_SELECTORS:
            issues.append(PipelineIssue("wrong_stage", stage, tid))
            continue
        if tid not in registry.registered_ids():
            issues.append(PipelineIssue("technique_unavailable", stage, tid))
            continue
        try:
            registry.validate_config(tid, ref.config)
        except ValidationError as exc:
            issues.append(
                PipelineIssue(
                    "invalid_config", stage, tid, _field_names(exc, registry.plugin(tid).manifest.config_model)
                )
            )
        if tid in seen:
            issues.append(PipelineIssue("duplicate_selector", stage, tid))
        seen.add(tid)

    reranker_config = None
    if spec.reranker is not None:
        reranker_config = slot("reranker", spec.reranker, "reranker", PLAYGROUND_RERANKERS)

    if version.state is not IndexState.READY:
        issues.append(PipelineIssue("index_not_ready", "retriever", spec.retriever.technique_id))

    tid = spec.retriever.technique_id
    if retriever_config is not None:
        lexical = getattr(retriever_config, "lexical", None) if tid == "R06" else None
        if tid in ("R02", "R06"):
            dim = embedding_profile.capabilities.embedding_dim
            key = (
                embedding_key_for(embedding_profile.provider, embedding_profile.model, dim) if dim is not None else None
            )
            if key != version.embedding_key:
                issues.append(PipelineIssue("incompatible_embedding", "retriever", tid))
        if (tid == "R04" or lexical == "R04") and not full_text_available:
            issues.append(PipelineIssue("fts_unavailable", "retriever", tid))
        if tid == "R03" and version.chunk_count > retriever_config.max_chunks:
            issues.append(PipelineIssue("lexical_corpus_too_large", "retriever", tid, ("max_chunks",)))
        if lexical == "R03" and version.chunk_count > BM25Config().max_chunks:
            issues.append(PipelineIssue("lexical_corpus_too_large", "retriever", tid))

    if reranker_config is not None and spec.reranker is not None:
        rerank_id = spec.reranker.technique_id
        if not reranker_available:
            issues.append(PipelineIssue("reranker_unavailable", "reranker", rerank_id))
        k = getattr(retriever_config, "k", None)
        if k is not None and k > reranker_config.max_candidates:
            issues.append(PipelineIssue("rerank_too_many_candidates", "reranker", rerank_id, ("k", "max_candidates")))

    return tuple(issues)
