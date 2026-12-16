"""Local, bounded composition point for one answer run."""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from rag_foundry_contracts.runs import RunRequest, RunResponse
from rag_foundry_domain import Scope
from rag_foundry_domain.errors import IndexingError, RunError
from rag_foundry_domain.indexing import IndexState
from rag_foundry_domain.prompts import CachedPromptTemplateStore, PromptTemplateCache, active_template
from rag_foundry_domain.run_usage import MonthlyCapSource, NoMonthlyCap, RunUsageStatus, month_start
from rag_foundry_domain.runtime_settings import RunSettings, RuntimeSettings
from rag_foundry_domain.settings_store import RuntimeSettingsService
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_domain.uow_adapters import per_call_indexes
from rag_foundry_indexing import DenseConfig, DenseRetriever, NoRetrieval, NoRetrievalConfig
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_providers.adapters.ollama import ollama_chat_profile, ollama_embedding_profile
from rag_foundry_providers.budget import BudgetedChatModel, BudgetedEmbeddingModel, RunBudget
from rag_foundry_providers.config import Endpoint
from rag_foundry_providers.factories import AdapterRegistry, default_adapter_registry
from rag_foundry_providers.ledger import RecordingChatModel, RecordingEmbeddingModel, UsageLedger
from rag_foundry_providers.ports import ChatModel, EmbeddingModel
from rag_foundry_providers.resilience import ResilientChatModel, ResilientEmbeddingModel, RetryPolicy

from rag_foundry_answering.cost_estimate import RunEstimate, estimate_answer_run
from rag_foundry_answering.events import AnswerSink
from rag_foundry_answering.gate import default_min_score
from rag_foundry_answering.prompt import validate_template
from rag_foundry_answering.service import AnswerConfig, AnswerService, RunPrompts
from rag_foundry_answering.stages import StageRecorder, StageTimedEmbedding
from rag_foundry_answering.usage_rows import build_run_usage


def retry_policy(run: RunSettings) -> RetryPolicy:
    return RetryPolicy(
        max_attempts=run.max_attempts,
        attempt_timeout_s=run.attempt_timeout_s,
        retry_timeouts_for_local=run.retry_timeouts_for_local,
    )


@dataclass(frozen=True)
class EstimateResult:
    estimate: RunEstimate
    monthly_cap_usd: Decimal | None
    blocked_by_cap: bool


@dataclass(frozen=True)
class _Plan:
    retriever_cls: type
    version: object
    snap: object
    prompts: RunPrompts
    estimate: RunEstimate


_NO_CAP = NoMonthlyCap()


def _utc_now() -> datetime:
    return datetime.now(UTC)


ModelFactory = Callable[[UsageLedger, RunBudget, RetryPolicy, int], tuple[ChatModel, EmbeddingModel]]

_RETRIEVERS = {"R01": NoRetrieval, "R02": DenseRetriever}
_LOG = logging.getLogger(__name__)


def ollama_model_factory(base_url: str, *, adapters: AdapterRegistry | None = None) -> ModelFactory:
    """Build the local Resilient(Budgeted(Recording(adapter))) model chain."""
    endpoint = Endpoint(id="ollama", adapter="ollama", base_url=base_url, local=True)
    registry = adapters or default_adapter_registry()

    def factory(
        ledger: UsageLedger, budget: RunBudget, retry: RetryPolicy, max_output_tokens: int
    ) -> tuple[ChatModel, EmbeddingModel]:
        chat = registry.build(ollama_chat_profile(), endpoint)
        embedder = registry.build(ollama_embedding_profile(), endpoint)
        return (
            ResilientChatModel(
                BudgetedChatModel(
                    RecordingChatModel(chat, ledger), budget, default_max_output_tokens=max_output_tokens
                ),
                retry,
            ),
            ResilientEmbeddingModel(BudgetedEmbeddingModel(RecordingEmbeddingModel(embedder, ledger), budget), retry),
        )

    return factory


class RunSlot:
    """One reserved unit of the runner's shared concurrency limit; `release()` is idempotent."""

    def __init__(self, runner: "LocalRunner") -> None:
        self._runner = runner
        self._released = False

    @property
    def released(self) -> bool:
        return self._released

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._runner._active -= 1


class LocalRunner:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        anchors: AnchorService,
        *,
        model_factory: ModelFactory,
        base: RuntimeSettings,
        file_keys: frozenset[str] = frozenset(),
        prompt_cache: PromptTemplateCache | None = None,
        service: AnswerService | None = None,
        cap_source: MonthlyCapSource = _NO_CAP,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._uow = uow
        self._anchors = anchors
        self._model_factory = model_factory
        self._base, self._file_keys = base, frozenset(file_keys)
        self._cache = prompt_cache or PromptTemplateCache()
        self._service = service or AnswerService(anchors)
        self._max_concurrent = base.run.max_concurrent
        self._active = 0
        self._cap_source = cap_source
        self._clock = clock

    def reserve(self) -> RunSlot:
        """Take one slot of the single concurrency limit shared by sync and streamed runs."""
        if self._active >= self._max_concurrent:
            raise RunError("too_many_runs")
        self._active += 1
        return RunSlot(self)

    @staticmethod
    def _check_request(request: RunRequest):
        retriever_cls = _RETRIEVERS.get(request.technique_id)
        if retriever_cls is None:
            raise RunError("unsupported_technique")
        if request.technique_id == "R02" and request.index_version_id is None:
            raise RunError("index_version_required")
        if request.technique_id != "R02" and request.index_version_id is not None:
            raise RunError("index_version_not_allowed")
        return retriever_cls

    async def _plan(self, scope: Scope, request: RunRequest) -> _Plan:
        """Read-only planning step: checks, ready version, settings, templates and the cost upper bound."""
        retriever_cls = self._check_request(request)
        version = None
        async with self._uow(read_only=True) as uow:
            if request.technique_id == "R02":
                version = await self._ready_version(uow, scope, request)
            snap = await RuntimeSettingsService(self._base, file_keys=self._file_keys, repo=uow.settings).run_snapshot(
                scope
            )
            prompts = CachedPromptTemplateStore(uow.prompts, self._cache)
            run_prompts = RunPrompts(
                await active_template(prompts, "grounded"),
                await active_template(prompts, "ungrounded"),
            )
            longest = await uow.indexes.max_chunk_chars(scope, version.id) if version is not None else 0
        validate_template(run_prompts.grounded, "grounded")
        validate_template(run_prompts.ungrounded, "ungrounded")
        # Throwaway ledger and budget: the models are only asked for their profiles, never called.
        chat, embedder = self._model_factory(
            UsageLedger(),
            RunBudget(Decimal("0"), max_calls=2 * snap.run.max_attempts),
            retry_policy(snap.run),
            snap.answer.max_output_tokens,
        )
        estimate = estimate_answer_run(
            technique_id=request.technique_id,
            question=request.question,
            chat_profile=chat.profile,
            embed_profile=embedder.profile,
            grounded=run_prompts.grounded,
            ungrounded=run_prompts.ungrounded,
            k=request.k,
            max_evidence_chars=snap.answer.max_evidence_chars,
            longest_chunk_chars=longest,
            max_output_tokens=snap.answer.max_output_tokens,
            max_attempts=snap.run.max_attempts,
        )
        return _Plan(retriever_cls, version, snap, run_prompts, estimate)

    async def _cap_verdict(self, scope: Scope, estimate: RunEstimate) -> tuple[Decimal | None, str | None]:
        """Return (monthly cap, error code or None). Only paid steps are ever checked against the cap."""
        if estimate.paid_steps == 0:
            return None, None
        cap = await self._cap_source.monthly_cap(scope)
        if cap is None:
            return None, None
        if estimate.total_max_usd is None:
            return cap, "cost_unbounded"
        async with self._uow(read_only=True) as uow:
            spent = await uow.run_usage.cap_spent(scope, since=month_start(self._clock()))
        return cap, ("monthly_cap_reached" if spent + estimate.total_max_usd > cap else None)

    async def _check_cap(self, scope: Scope, estimate: RunEstimate) -> None:
        _cap, code = await self._cap_verdict(scope, estimate)
        if code is not None:
            raise RunError(code)

    async def estimate(self, scope: Scope, request: RunRequest) -> EstimateResult:
        """Upper bound of one run; no model call."""
        plan = await self._plan(scope, request)
        cap, code = await self._cap_verdict(scope, plan.estimate)
        return EstimateResult(plan.estimate, cap, code is not None)

    async def precheck(self, scope: Scope, request: RunRequest) -> None:
        """Raise the errors `run` would raise for the technique, index and monthly cap, before any run starts."""
        plan = await self._plan(scope, request)
        await self._check_cap(scope, plan.estimate)

    @staticmethod
    async def _ready_version(uow, scope: Scope, request: RunRequest):
        version = await uow.indexes.get_index_version(scope, request.index_version_id)
        if version.state is not IndexState.READY:
            raise IndexingError("not_ready")
        return version

    async def _save_usage(
        self,
        scope: Scope,
        request: RunRequest,
        run_id: str,
        actor: str | None,
        status: RunUsageStatus,
        stages: StageRecorder,
        estimate: RunEstimate,
        local_by_profile: dict[str, bool],
    ) -> bool:
        """Write the usage rows in one short write UoW; never called while a model call runs."""
        try:
            new = build_run_usage(
                run_id=run_id,
                actor=actor or "local",
                technique_id=request.technique_id,
                question=request.question,
                status=status,
                summaries=stages.summaries(),
                unclaimed=stages.unclaimed(),
                estimate=estimate,
                local_by_profile=local_by_profile,
            )
            async with self._uow() as uow:
                await uow.run_usage.record(scope, new, self._clock())
                await uow.commit()
        except Exception as exc:
            # Codes and type names only; never question text.
            _LOG.warning(
                "usage_not_recorded run_id=%s error=%s code=%s", run_id, type(exc).__name__, getattr(exc, "code", None)
            )
            return False
        return True

    async def run(
        self,
        scope: Scope,
        request: RunRequest,
        *,
        sink: AnswerSink | None = None,
        run_id: str | None = None,
        slot: RunSlot | None = None,
        actor: str | None = None,
    ) -> RunResponse:
        """Any gated tool source built for a run must use `actor` (None only for the local CLI).

        LocalRunner builds no tool sources today.
        A disconnect does not cancel a run; its slot is held through completion or deadline (cancel at P8.4)."""
        if slot is not None and slot.released:
            raise RuntimeError("run slot already released")
        slot = slot if slot is not None else self.reserve()
        try:
            plan = await self._plan(scope, request)
            retriever_cls, version, snap, run_prompts = plan.retriever_cls, plan.version, plan.snap, plan.prompts
            await self._check_cap(scope, plan.estimate)
            run_id = run_id or str(uuid.uuid4())
            run_retry = retry_policy(snap.run)
            ledger = UsageLedger()
            stages = StageRecorder(sink, ledger)  # sink may be None: records are kept for the usage rows
            budget = RunBudget(
                Decimal("0"), max_calls=2 * snap.run.max_attempts
            )  # fixed: ADR-0014 D3, two model calls per attempt
            chat, embedder = self._model_factory(ledger, budget, run_retry, snap.answer.max_output_tokens)
            if chat.profile.capabilities.local is not True or embedder.profile.capabilities.local is not True:
                raise RunError("non_local_model")
            min_score = request.min_score
            if version is not None and min_score is None:
                dim = embedder.profile.capabilities.embedding_dim
                min_score = (
                    default_min_score(embedder.profile.provider, embedder.profile.model, dim, snap.answer.min_scores)
                    if dim
                    else None
                )
                if min_score is None:
                    raise RunError("abstention_threshold_unset")
            if version is None:
                retriever = NoRetrieval(NoRetrievalConfig())
            else:
                retriever = DenseRetriever(
                    DenseConfig(k=request.k),
                    scope=scope,
                    index_version=version,
                    index=per_call_indexes(self._uow),
                    embedder=StageTimedEmbedding(embedder, stages),
                )
            local_by_profile = {
                chat.profile.id: chat.profile.capabilities.local is True,
                embedder.profile.id: embedder.profile.capabilities.local is True,
            }

            async def save(status: RunUsageStatus) -> bool:
                return await self._save_usage(
                    scope, request, run_id, actor, status, stages, plan.estimate, local_by_profile
                )

            try:
                try:
                    async with asyncio.timeout(snap.run.deadline_s):
                        response = await self._service.answer(
                            scope,
                            request.question,
                            retriever=retriever,
                            technique_version=retriever_cls.manifest.version,
                            index_version=version,
                            chat=chat,
                            ledger=ledger,
                            config=AnswerConfig(
                                k=request.k,
                                min_score=min_score,
                                max_output_tokens=snap.answer.max_output_tokens,
                                temperature=snap.answer.temperature,
                                max_evidence_chars=snap.answer.max_evidence_chars,
                            ),
                            prompts=run_prompts,
                            settings_sha256=snap.sha256(),
                            sink=sink,
                            stages=stages,
                            run_id=run_id,
                        )
                except TimeoutError:
                    # Only the run deadline maps to run_timeout; other timeouts keep their own type.
                    raise RunError("run_timeout") from None
            except Exception:
                await save("failed")
                raise
            except BaseException:
                # Cancellation: try once, shielded, then let it continue. Records of a stage that was
                # cancelled have no summary; build_run_usage puts them in the `other` row via unclaimed().
                with contextlib.suppress(BaseException):
                    await asyncio.shield(save("cancelled"))
                raise
            if not await save(str(response.status)):
                response = response.model_copy(update={"warnings": (*response.warnings, "usage_not_recorded")})
            _LOG.info(
                "run_id=%s status=%s reason=%s model_calls=%d",
                response.run_id,
                response.status,
                response.abstention_reason,
                response.usage.model_calls,
            )
            _LOG.info("run_id=%s settings=%s", response.run_id, snap.effective_json())
            return response
        except Exception as exc:
            # Codes and type names only; never question, answer or exception text.
            _LOG.info("run status=error error=%s code=%s", type(exc).__name__, getattr(exc, "code", None))
            raise
        finally:
            slot.release()
