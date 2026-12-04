"""Retrieval pipeline validation and preview runs for the playground.

`validate_pipeline` is pure: no provider call, no chunk read. `RetrievalPlayground.run` takes only injected
callables (no import of the answering package) and never calls a chat or generation model.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ValidationError
from rag_foundry_contracts.pipelines import RetrievalPipelineSpec, StageRef
from rag_foundry_contracts.source import SourceAnchor
from rag_foundry_domain import Scope
from rag_foundry_domain.errors import IndexingError, RunError
from rag_foundry_domain.indexing import IndexState, IndexVersion, embedding_key_for
from rag_foundry_domain.runtime_settings import RunSettings
from rag_foundry_providers.budget import RunBudget
from rag_foundry_providers.capabilities import ModelProfile
from rag_foundry_providers.ledger import UsageLedger
from rag_foundry_providers.ports import EmbeddingModel, Reranker
from rag_foundry_providers.resilience import RetryPolicy
from rag_foundry_providers.usage import Operation
from rag_foundry_techniques import RetrievalResult, RetrievedChunk
from rag_foundry_techniques.catalogue import Catalogue
from rag_foundry_techniques.registry import TechniqueRegistry

from rag_foundry_indexing.bm25 import BM25Config, BM25Retriever
from rag_foundry_indexing.cross_encoder_rerank import CrossEncoderReranker
from rag_foundry_indexing.fts import FtsRetriever
from rag_foundry_indexing.hybrid import HybridRetriever
from rag_foundry_indexing.mmr import MmrSelector
from rag_foundry_indexing.retrievers import DenseRetriever
from rag_foundry_indexing.selection import EvidenceDedup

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


class PipelineInvalidError(Exception):
    """Raised before any model call when validation finds issues. Carries content-free issues only."""

    def __init__(self, issues: tuple[PipelineIssue, ...]) -> None:
        super().__init__("pipeline_invalid")
        self.issues = issues


@dataclass(frozen=True)
class PreviewHit:
    hit: RetrievedChunk
    anchors: tuple[SourceAnchor, ...]


@dataclass(frozen=True)
class PreviewStage:
    technique_id: str
    technique_version: str
    fidelity: str
    hits_in: int  # a retriever has no input, so it reports 0
    hits_out: int
    dropped: int


@dataclass(frozen=True)
class PreviewPins:
    index_version_id: str
    embedding_key: str
    chunker_id: str
    chunker_version: str
    reranker_model: str | None


@dataclass(frozen=True)
class PreviewUsage:
    embedding_calls: int
    rerank_calls: int
    input_tokens: int


@dataclass(frozen=True)
class PreviewResult:
    hits: tuple[PreviewHit, ...]
    stages: tuple[PreviewStage, ...]
    pins: PreviewPins
    usage: PreviewUsage


EmbedderFactory = Callable[[UsageLedger, RunBudget, RetryPolicy], EmbeddingModel]
RerankerFactory = Callable[[], Reranker | None]
RunSettingsProvider = Callable[[Scope], Awaitable[RunSettings]]


class _Ctx:
    """Per-run build context. The embedder is created lazily, so lexical-only pipelines never create one."""

    def __init__(self, scope: Scope, version: IndexVersion, indexes: Any, embedder: Callable[[], EmbeddingModel]):
        self.scope, self.version, self.indexes = scope, version, indexes
        self._embedder_factory = embedder
        self._embedder: EmbeddingModel | None = None

    def embedder(self) -> EmbeddingModel:
        if self._embedder is None:
            self._embedder = self._embedder_factory()
        return self._embedder


_RETRIEVER_BUILDERS: dict[str, Callable[[_Ctx, Any], Any]] = {
    "R02": lambda c, cfg: DenseRetriever(
        cfg, scope=c.scope, index_version=c.version, index=c.indexes, embedder=c.embedder()
    ),
    "R03": lambda c, cfg: BM25Retriever(cfg, scope=c.scope, index_version=c.version, index=c.indexes),
    "R04": lambda c, cfg: FtsRetriever(cfg, scope=c.scope, index_version=c.version, index=c.indexes),
    "R06": lambda c, cfg: HybridRetriever(
        cfg,
        scope=c.scope,
        index_version=c.version,
        index=c.indexes,
        embedder=c.embedder(),
        full_text=c.indexes if cfg.lexical == "R04" else None,
    ),
}
_SELECTOR_BUILDERS: dict[str, Callable[[_Ctx, Any], Any]] = {
    "R09": lambda c, cfg: MmrSelector(cfg, scope=c.scope, index_version=c.version, index=c.indexes, vectors=c.indexes),
    "R10": lambda c, cfg: EvidenceDedup(cfg),
}


def _require_local(profile: ModelProfile) -> None:
    if profile.capabilities.local is not True:
        raise RunError("non_local_model")


class RetrievalPlayground:
    def __init__(
        self,
        *,
        indexes: Any,
        anchors: Any,
        embedder_factory: EmbedderFactory,
        reranker_factory: RerankerFactory,
        run_settings: RunSettingsProvider,
        catalogue: Catalogue,
        registry: TechniqueRegistry,
        embedding_profile: ModelProfile,
        full_text_available: bool,
        reranker_available: bool,
    ) -> None:
        self._indexes, self._anchors = indexes, anchors
        self._embedder_factory, self._reranker_factory = embedder_factory, reranker_factory
        self._run_settings = run_settings
        self._catalogue, self._registry = catalogue, registry
        self._embedding_profile = embedding_profile
        self._full_text_available, self._reranker_available = full_text_available, reranker_available

    async def run(self, scope: Scope, spec: RetrievalPipelineSpec, query: str) -> PreviewResult:
        version = await self._indexes.get_index_version(scope, spec.index_version_id)
        issues = validate_pipeline(
            spec,
            version=version,
            catalogue=self._catalogue,
            registry=self._registry,
            embedding_profile=self._embedding_profile,
            full_text_available=self._full_text_available,
            reranker_available=self._reranker_available,
        )
        if issues:
            raise PipelineInvalidError(issues)
        # Re-read in scope right before running: state may have changed since validation.
        version = await self._indexes.get_index_version(scope, spec.index_version_id)
        if version.state is not IndexState.READY:
            raise IndexingError("not_ready")
        run = await self._run_settings(scope)
        retry = RetryPolicy(
            max_attempts=run.max_attempts,
            attempt_timeout_s=run.attempt_timeout_s,
            retry_timeouts_for_local=run.retry_timeouts_for_local,
        )
        ledger = UsageLedger()
        budget = RunBudget(Decimal("0"), max_calls=run.max_attempts)

        def make_embedder() -> EmbeddingModel:
            embedder = self._embedder_factory(ledger, budget, retry)
            _require_local(embedder.profile)
            return embedder

        # Check the reranker before any embedding call so a bad reranker costs nothing.
        reranker: Reranker | None = None
        if spec.reranker is not None:
            reranker = self._reranker_factory()
            if reranker is None:
                raise PipelineInvalidError(
                    (PipelineIssue("reranker_unavailable", "reranker", spec.reranker.technique_id),)
                )
            _require_local(reranker.profile)

        ctx = _Ctx(scope, version, self._indexes, make_embedder)
        try:
            async with asyncio.timeout(run.deadline_s):
                return await self._execute(scope, spec, query, version, ctx, ledger, reranker)
        except TimeoutError:
            raise RunError("run_timeout") from None

    async def _execute(
        self,
        scope: Scope,
        spec: RetrievalPipelineSpec,
        query: str,
        version: IndexVersion,
        ctx: _Ctx,
        ledger: UsageLedger,
        reranker_model_port: Reranker | None,
    ) -> PreviewResult:
        stages: list[PreviewStage] = []

        def stage(tid: str, count_in: int, count_out: int) -> None:
            manifest = self._registry.plugin(tid).manifest
            stages.append(
                PreviewStage(
                    technique_id=tid,
                    technique_version=manifest.version,
                    fidelity=manifest.fidelity.value,
                    hits_in=count_in,
                    hits_out=count_out,
                    dropped=max(count_in - count_out, 0),
                )
            )

        retriever_id = spec.retriever.technique_id
        retriever = _RETRIEVER_BUILDERS[retriever_id](
            ctx, self._registry.validate_config(retriever_id, spec.retriever.config)
        )
        result: RetrievalResult = await retriever.retrieve(query)
        stage(retriever_id, 0, len(result.hits))

        for ref in spec.selectors:
            tid = ref.technique_id
            selector = _SELECTOR_BUILDERS[tid](ctx, self._registry.validate_config(tid, ref.config))
            before = len(result.hits)
            selected = selector.select(result)
            if asyncio.iscoroutine(selected):
                selected = await selected
            result = selected.result if tid == "R10" else selected
            stage(tid, before, len(result.hits))

        reranker_model: str | None = None
        rerank_calls = 0
        rerank_tokens = 0
        if spec.reranker is not None:
            reranker = reranker_model_port
            assert reranker is not None
            rid = spec.reranker.technique_id
            config = self._registry.validate_config(rid, spec.reranker.config)
            before = len(result.hits)
            reranked = await CrossEncoderReranker(config, reranker=reranker).rerank(query, result)
            result = reranked.result
            reranker_model = reranked.trace.model
            rerank_calls = len(reranked.trace.usage)
            rerank_tokens = sum(u.input_tokens for u in reranked.trace.usage)
            stage(rid, before, len(result.hits))

        hits = []
        for hit in result.hits:
            anchors = await self._anchors.anchors_for_span(scope, hit.extraction_view_id, hit.start, hit.end)
            hits.append(PreviewHit(hit=hit, anchors=tuple(anchors)))
        embeds = ledger.totals(operation=Operation.EMBED)
        return PreviewResult(
            hits=tuple(hits),
            stages=tuple(stages),
            pins=PreviewPins(
                index_version_id=version.id,
                embedding_key=version.embedding_key,
                chunker_id=version.chunker_id,
                chunker_version=version.chunker_version,
                reranker_model=reranker_model,
            ),
            usage=PreviewUsage(
                embedding_calls=embeds.calls,
                rerank_calls=rerank_calls,
                input_tokens=embeds.input_tokens + rerank_tokens,
            ),
        )
