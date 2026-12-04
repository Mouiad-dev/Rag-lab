"""R32 adaptive routing (RT-QUERY), rule policy level L1: one route per question, run inside `GraphRunner`.

Routes: `direct` (R01, no retrieval), `retrieval` (the configured retriever through `AnswerService`) and `advanced`
(a nested R29 corrective run). The rules are explicit and explainable; no model is called to route. The L2 classifier
and the L3 LLM fallback of ROUTER_DESIGN need about 300 oracle labels and are not built here. Fidelity: adaptation.

Nested run: the advanced route runs `CorrectiveRagWorkflow` with the outer budgeted chat, with limits that are what
the outer run has left (fixed in the `route` node and checkpointed, so a resume gives the inner run the same
allowance), under the run id `uuid5(outer run id, "R29")` and the same checkpointer. An outer resume continues the
inner run through `CorrectiveRagWorkflow.resume`. An inner `budget_exhausted` or `no_progress` becomes the status and
reason of the returned `WorkflowAnswer`; the outer graph itself ends as completed in that case, because the answer
(an abstention) is final.

The trace holds the decision, counters and the inner trace; never question text.
"""

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, ClassVar, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, ConfigDict, Field
from rag_foundry_contracts.runs import RunResponse
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_domain.indexing import IndexVersion
from rag_foundry_indexing.query_transform import hard_constraints
from rag_foundry_indexing.retrievers import NoRetrieval, NoRetrievalConfig
from rag_foundry_providers.ledger import RecordingChatModel, UsageLedger
from rag_foundry_providers.ports import ChatModel
from rag_foundry_techniques import Fidelity, PluginKind, PluginManifest
from rag_foundry_techniques.kinds import RetrievalResult
from rag_foundry_workflows import (
    GraphRunner,
    NodeResult,
    WorkflowContext,
    WorkflowLimits,
    WorkflowState,
    memory_checkpointer,
    remaining_budget,
)

from rag_foundry_answering._workflow_common import _abstain_output, _count, _stored_output
from rag_foundry_answering.crag import CorrectiveRagWorkflow, CragConfig
from rag_foundry_answering.service import AnswerConfig, AnswerService, RunPrompts
from rag_foundry_answering.workflow_answer import WorkflowAnswer

Route = Literal["direct", "retrieval", "advanced"]
ROUTES: tuple[str, ...] = ("direct", "retrieval", "advanced")
COHORTS = ("en", "ar", "mixed", "unanswerable")
_FROZEN = ConfigDict(frozen=True, extra="forbid")
_SMALL_TALK = {"hi", "thanks", "\u0645\u0631\u062d\u0628\u0627", "\u0634\u0643\u0631\u0627"}
_CONNECTORS = re.compile(
    r"(?<!\w)(?:and|then|compare|difference between|\u062b\u0645|\u0642\u0627\u0631\u0646"
    r"|\u0627\u0644\u0641\u0631\u0642 \u0628\u064a\u0646|\u0648)(?!\w)"
)
_WORDS = re.compile(r"\w+")


class RouteCost(BaseModel):
    model_config = _FROZEN

    model_calls: int = 0
    usd: str = "0"


class RouteDecision(BaseModel):
    """One routing decision (the ROUTER_DESIGN section 3 contract, with these deviations).

    - `confidence` is None: rules are not calibrated.
    - `params` and `alternatives` are always empty.
    - `choice` uses route names; the trace records the catalogue ids (`R01`, the retriever's id, `R29`).
    `features` holds numbers and booleans only, never question text.
    """

    model_config = _FROZEN

    router_id: Literal["RT-QUERY"] = "RT-QUERY"
    router_version: str = "1.0.0"
    policy_level: Literal["L0", "L1"] = "L1"
    choice: Route
    rule: str
    confidence: float | None = None
    reason: str
    features: dict[str, int | float | bool]
    params: dict[str, Any] = Field(default_factory=dict)
    alternatives: list[Any] = Field(default_factory=list)
    fallback_used: bool = False
    forced: bool = False
    cost: RouteCost = Field(default_factory=RouteCost)  # the router calls no model


class RoutingConfig(BaseModel):
    model_config = _FROZEN

    forced: Route | None = None
    allow_direct: bool = True
    advanced_min_clauses: int = Field(default=2, ge=2, le=10)
    max_rule_chars: int = Field(default=600, ge=1, le=2000)
    limits: WorkflowLimits = Field(default_factory=WorkflowLimits)


def query_features(question: str, *, has_index: bool) -> dict[str, int | float | bool]:
    text = question.casefold()
    words = _WORDS.findall(text)
    letters = [ch for ch in question if ch.isalpha()]
    arabic = sum(1 for ch in letters if "\u0600" <= ch <= "\u06ff")
    return {
        "length": len(question),
        "arabic_share": round(arabic / len(letters), 3) if letters else 0.0,
        "clauses": 1 + len(_CONNECTORS.findall(text)),
        "hard_constraints": len(hard_constraints(question)),
        "small_talk": bool(words) and len(words) <= 4 and words[0] in _SMALL_TALK,
        "has_index": has_index,
    }


class RuleRouter:
    def __init__(self, config: RoutingConfig | None = None) -> None:
        self.config = config or RoutingConfig()

    def decide(self, features: Mapping[str, int | float | bool]) -> RouteDecision:
        cfg = self.config
        feats = dict(features)

        def made(choice: Route, rule: str, reason: str, **extra: Any) -> RouteDecision:
            return RouteDecision(choice=choice, rule=rule, reason=reason, features=feats, **extra)

        if cfg.forced is not None:
            return made(cfg.forced, "forced", "the route was forced by configuration", forced=True)
        if not feats["has_index"]:
            return made("direct", "no_index", "no index is available, so nothing can be retrieved")
        if int(feats["length"]) > cfg.max_rule_chars:
            return made(
                "retrieval",
                "too_long",
                "the question is longer than the rules were written for; the L0 default applies",
                policy_level="L0",
                fallback_used=True,
            )
        if feats["small_talk"] and feats["hard_constraints"] == 0 and cfg.allow_direct:
            return made("direct", "small_talk", "small talk without constraints needs no retrieval")
        if int(feats["clauses"]) >= cfg.advanced_min_clauses:
            return made("advanced", "multi_clause", "the question has several clauses or asks for a comparison")
        return made("retrieval", "single_clause", "a single clause: plain retrieval is enough")


class _RecordingRetriever:
    """Not registered: passes retrieval through and remembers which technique answered."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.technique_id: str | None = None

    async def retrieve(self, question: str) -> RetrievalResult:
        result = await self._inner.retrieve(question)
        self.technique_id = result.technique_id
        return result


def _inner_output(inner: WorkflowAnswer) -> dict[str, Any]:
    if inner.response is not None:
        return _stored_output(inner.response)
    if inner.answer is not None:  # the response did not fit the checkpoint: keep the reduced form
        return {
            "answer_status": inner.status,
            "reason": inner.reason,
            "response_json": None,
            "answer": inner.answer,
            "citation_anchor_ids": list(inner.citation_anchor_ids),
        }
    return _abstain_output(inner.reason or "no_relevant_evidence")


class AdaptiveRoutingWorkflow:
    manifest: ClassVar[PluginManifest] = PluginManifest(
        technique_id="R32",
        kind=PluginKind.WORKFLOW,
        version="1.0.0",
        fidelity=Fidelity.ADAPTATION,
        config_model=RoutingConfig,
    )
    WORKFLOW: ClassVar[PluginKind] = PluginKind.WORKFLOW
    ADAPTATION: ClassVar[Fidelity] = Fidelity.ADAPTATION

    def __init__(self, config: RoutingConfig | Mapping[str, Any] | None = None) -> None:
        if config is None:
            config = RoutingConfig()
        self.config = config if isinstance(config, RoutingConfig) else RoutingConfig.model_validate(dict(config))

    # ---- nodes -----------------------------------------------------------------------------------------------

    def _nodes(self) -> dict[str, Any]:
        cfg = self.config
        limits = cfg.limits
        router = RuleRouter(cfg)

        async def route(state: WorkflowState, ctx: WorkflowContext) -> NodeResult:
            features = query_features(state.question, has_index=ctx.services["index_version"] is not None)
            decision = router.decide(features)
            usd, calls = remaining_budget(state, limits)
            # Fixed here and checkpointed: route and execute each count one step. A resume reuses these numbers, and
            # the calls the inner run already made are not charged twice (they are in the inner checkpoint).
            allowance = {
                "calls": calls,
                "steps": limits.max_steps - state.step - 2,
                "wall_s": int(limits.max_wall_s - state.elapsed_s),
                "usd": str(usd),
            }
            return NodeResult(
                next="execute",
                notes={
                    "route_decision": decision.model_dump_json(),
                    "inner_allowance": json.dumps(allowance, separators=(",", ":")),
                },
            )

        async def execute(state: WorkflowState, ctx: WorkflowContext) -> NodeResult:
            decision = RouteDecision.model_validate_json(str(state.notes["route_decision"]))
            if decision.choice == "advanced":
                return await self._advanced(state, ctx)
            answer_config: AnswerConfig = ctx.services["answer_config"]
            recorder: Any
            if decision.choice == "direct":
                recorder = NoRetrieval(NoRetrievalConfig())
                index_version = None
            else:
                recorder = _RecordingRetriever(ctx.services["retriever"])
                index_version = ctx.services["index_version"]
            before = ctx.budget.snapshot().calls
            response: RunResponse = await ctx.services["answer_service"].answer(
                ctx.scope,
                state.question,
                prompts=ctx.services["prompts"],
                retriever=recorder,
                technique_version=ctx.services["technique_version"],
                index_version=index_version,
                chat=ctx.chat,
                ledger=ctx.services["ledger"],
                config=answer_config,
            )
            used = "R01" if decision.choice == "direct" else (recorder.technique_id or "unknown")
            return NodeResult(
                next=None,
                notes={
                    "route_technique_id": used,
                    "calls_generator": _count(state, "calls_generator") + ctx.budget.snapshot().calls - before,
                },
                output=_stored_output(response),
            )

        return {"route": route, "execute": execute}

    async def _advanced(self, state: WorkflowState, ctx: WorkflowContext) -> NodeResult:
        allowance = json.loads(str(state.notes["inner_allowance"]))
        notes: dict[str, Any] = {"route_technique_id": "R29"}
        if allowance["calls"] < 1 or allowance["steps"] < 1 or allowance["wall_s"] < 1:
            reason = "steps" if allowance["steps"] < 1 else ("time" if allowance["wall_s"] < 1 else "model_calls")
            return NodeResult(
                next=None,
                notes={**notes, "inner_status": "budget_exhausted", "inner_reason": reason},
                output=_abstain_output("budget_exhausted"),
            )
        inner_limits = self.config.limits.model_copy(
            update={
                "max_model_calls": min(self.config.limits.max_model_calls, allowance["calls"]),
                "max_steps": min(self.config.limits.max_steps, allowance["steps"]),
                "max_wall_s": min(self.config.limits.max_wall_s, allowance["wall_s"]),
                "max_usd": min(self.config.limits.max_usd, Decimal(allowance["usd"])),
            }
        )
        crag = CorrectiveRagWorkflow(CragConfig(limits=inner_limits))
        services = ctx.services
        common: dict[str, Any] = {
            "retriever": services["retriever"],
            "answer_service": services["answer_service"],
            "prompts": services["prompts"],
            "index_version": services["index_version"],
            "answer_config": services["answer_config"],
            "technique_version": services["technique_version"],
            "chat": ctx.chat,  # the outer budgeted chat: every inner call is also charged to the outer budget
            "ledger": UsageLedger(),  # the outer chat already records usage into the outer ledger
            "checkpointer": services["checkpointer"],
        }
        inner_run_id = str(uuid.uuid5(uuid.UUID(state.run_id), "R29"))
        try:
            inner = await crag.resume(ctx.scope, inner_run_id, **common)
        except WorkflowError as exc:
            if exc.code != "checkpoint_not_found":
                raise
            inner = await crag.answer(ctx.scope, state.question, run_id=inner_run_id, **common)
        notes["inner_trace"] = json.dumps(inner.trace, separators=(",", ":"), default=str)
        if inner.workflow_status in ("budget_exhausted", "no_progress"):
            notes["inner_status"] = inner.workflow_status
            notes["inner_reason"] = inner.exit_reason
        return NodeResult(next=None, notes=notes, output=_inner_output(inner))

    # ---- public API ------------------------------------------------------------------------------------------

    def _runner(self, checkpointer: BaseCheckpointSaver) -> GraphRunner:
        return GraphRunner(
            self.manifest.technique_id,
            self.manifest.version,
            self._nodes(),
            "route",
            self.config.limits,
            checkpointer,
        )

    @staticmethod
    def _services(
        retriever: Any,
        answer_service: AnswerService,
        prompts: RunPrompts,
        index_version: IndexVersion | None,
        answer_config: AnswerConfig,
        technique_version: str,
        ledger: UsageLedger,
        checkpointer: BaseCheckpointSaver,
    ) -> dict[str, Any]:
        return {
            "retriever": retriever,
            "answer_service": answer_service,
            "prompts": prompts,
            "index_version": index_version,
            "answer_config": answer_config,
            "technique_version": technique_version,
            "ledger": ledger,
            "checkpointer": checkpointer,
        }

    async def answer(
        self,
        scope: Scope,
        question: str,
        *,
        retriever: Any,
        answer_service: AnswerService,
        prompts: RunPrompts,
        index_version: IndexVersion | None,
        answer_config: AnswerConfig,
        technique_version: str,
        chat: ChatModel,
        ledger: UsageLedger,
        checkpointer: BaseCheckpointSaver | None = None,
        run_id: str | None = None,
    ) -> WorkflowAnswer:
        saver = checkpointer if checkpointer is not None else memory_checkpointer()
        state = await self._runner(saver).run(
            scope,
            run_id=run_id or str(uuid.uuid4()),
            question=question,
            chat=RecordingChatModel(chat, ledger),
            services=self._services(
                retriever, answer_service, prompts, index_version, answer_config, technique_version, ledger, saver
            ),
        )
        return self._finish(state)

    async def resume(
        self,
        scope: Scope,
        run_id: str,
        *,
        retriever: Any,
        answer_service: AnswerService,
        prompts: RunPrompts,
        index_version: IndexVersion | None,
        answer_config: AnswerConfig,
        technique_version: str,
        chat: ChatModel,
        ledger: UsageLedger,
        checkpointer: BaseCheckpointSaver,
    ) -> WorkflowAnswer:
        state = await self._runner(checkpointer).resume(
            scope,
            run_id=run_id,
            chat=RecordingChatModel(chat, ledger),
            services=self._services(
                retriever,
                answer_service,
                prompts,
                index_version,
                answer_config,
                technique_version,
                ledger,
                checkpointer,
            ),
        )
        return self._finish(state)

    def _finish(self, state: WorkflowState) -> WorkflowAnswer:
        notes = state.notes
        raw_decision = notes.get("route_decision")
        decision = RouteDecision.model_validate_json(raw_decision) if isinstance(raw_decision, str) else None
        raw_inner = notes.get("inner_trace")
        status = notes.get("inner_status")
        reason = notes.get("inner_reason")
        trace: dict[str, Any] = {
            "technique_id": "R32",
            "fidelity": "adaptation",
            "decision": decision.model_dump(mode="json") if decision is not None else None,
            "route_technique_id": notes.get("route_technique_id"),
            "inner": json.loads(raw_inner) if isinstance(raw_inner, str) else None,
            "calls_by_role": {"generator": _count(state, "calls_generator")},
            "model_calls": state.model_calls,
            "steps": state.step,
            "graph_exit_status": state.status,
            "graph_exit_reason": state.exit_reason,
        }
        common = {
            "workflow_status": status if isinstance(status, str) else state.status,
            "exit_reason": reason if isinstance(status, str) else state.exit_reason,
            "trace": trace,
        }
        if state.output is not None:
            raw = state.output.get("response_json")
            response = RunResponse.model_validate_json(raw) if isinstance(raw, str) else None
            reduced: dict[str, Any] = {}
            if "answer" in state.output:
                reduced = {
                    "answer": state.output["answer"],
                    "citation_anchor_ids": tuple(state.output.get("citation_anchor_ids", [])),
                }
            return WorkflowAnswer(
                status=state.output["answer_status"],
                reason=state.output.get("reason"),
                response=response,
                **reduced,
                **common,
            )
        stopped = {"budget_exhausted": "budget_exhausted", "cancelled": "cancelled"}
        return WorkflowAnswer(
            status="abstained", reason=stopped.get(state.status, "no_relevant_evidence"), response=None, **common
        )


def evaluate_router(cases: Sequence[Mapping[str, Any]], decisions: Sequence[RouteDecision]) -> dict[str, Any]:
    """Route accuracy, confusion, fallback rate and per-cohort accuracy.

    A case is correct when the chosen route is in its `acceptable` set. The confusion row is the chosen route when it
    is correct, else the case's first acceptable route; the column is the chosen route.
    """
    if len(cases) != len(decisions):
        raise ValueError("cases and decisions differ in length")
    confusion = {row: dict.fromkeys(ROUTES, 0) for row in ROUTES}
    cohorts = {name: {"n": 0, "correct": 0} for name in COHORTS}
    per_case: list[dict[str, Any]] = []
    for case, decision in zip(cases, decisions, strict=True):
        acceptable = list(case["acceptable"])
        ok = decision.choice in acceptable
        confusion[decision.choice if ok else acceptable[0]][decision.choice] += 1
        bucket = cohorts[case["cohort"]]
        bucket["n"] += 1
        bucket["correct"] += int(ok)
        per_case.append(
            {
                "id": case["id"],
                "cohort": case["cohort"],
                "rule": decision.rule,
                "choice": decision.choice,
                "acceptable": acceptable,
                "correct": ok,
            }
        )
    n = len(cases)
    correct = sum(1 for item in per_case if item["correct"])
    fallbacks = sum(1 for d in decisions if d.fallback_used)
    return {
        "n": n,
        "correct": correct,
        "accuracy": correct / n if n else None,
        "confusion": confusion,
        "fallback_count": fallbacks,
        "fallback_rate": fallbacks / n if n else None,
        "per_cohort": {
            name: {**b, "accuracy": b["correct"] / b["n"] if b["n"] else None} for name, b in cohorts.items()
        },
        "per_case": per_case,
    }
