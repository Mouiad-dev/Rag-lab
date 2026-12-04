"""R44 web fallback: an adaptation of CRAG's web-search action (Yan et al., 2024).

The query comes from the deterministic privacy minimiser, snippets are graded individually with
``CRAG_GRADE_SYSTEM_V1``, and there is no page fetch or strip refinement. Ambiguous corpus evidence
keeps R29's partial answer and is never mixed with web evidence.
"""

import hashlib
import json
import uuid
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, ClassVar

from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, ConfigDict, Field
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_domain.indexing import IndexVersion
from rag_foundry_indexing.query_transform import call_json
from rag_foundry_providers.ledger import RecordingChatModel, UsageLedger
from rag_foundry_providers.ports import ChatModel
from rag_foundry_providers.web_search import WebSearch
from rag_foundry_techniques import Fidelity, PluginKind, PluginManifest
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
from rag_foundry_answering.crag import (
    CRAG_GRADE_PROMPT_SHA256,
    CRAG_GRADE_SYSTEM_V1,
    GRADE_LABELS,
    GRADE_SCHEMA,
    CorrectiveRagWorkflow,
    CragConfig,
)
from rag_foundry_answering.service import AnswerConfig, AnswerService, RunPrompts
from rag_foundry_answering.web_answer import WEB_ANSWER_SYSTEM_V1, WebAnswer, WebAnswerGenerator
from rag_foundry_answering.web_policy import WebDecision, WebFallbackPolicy, WebGate
from rag_foundry_answering.workflow_answer import WorkflowAnswer

_FROZEN = ConfigDict(frozen=True, extra="forbid")
_WEB_GRADE_CALLS = "calls_web_grader"


class WebFallbackConfig(BaseModel):
    model_config = _FROZEN

    policy: WebFallbackPolicy = Field(default_factory=WebFallbackPolicy)
    grader_tokens: int = Field(default=64, ge=16, le=512)
    limits: WorkflowLimits = Field(default_factory=WorkflowLimits)


def _policy_hash(policy: WebFallbackPolicy) -> str:
    return hashlib.sha256(policy.model_dump_json().encode("utf-8")).hexdigest()


def _web_abstain(reason: str) -> WebAnswer:
    from rag_foundry_answering.web_answer import WebFreshness

    return WebAnswer(
        status="abstained",
        reason=reason,
        answer=None,
        sentences=(),
        sources=(),
        freshness=WebFreshness(newest_published=None, oldest_published=None, undated=False),
        warnings=(),
    )


class WebFallbackWorkflow:
    manifest: ClassVar[PluginManifest] = PluginManifest(
        technique_id="R44",
        kind=PluginKind.WORKFLOW,
        version="1.0.0",
        fidelity=Fidelity.ADAPTATION,
        config_model=WebFallbackConfig,
    )
    WORKFLOW: ClassVar[PluginKind] = PluginKind.WORKFLOW
    ADAPTATION: ClassVar[Fidelity] = Fidelity.ADAPTATION

    def __init__(self, config: WebFallbackConfig | Mapping[str, Any] | None = None) -> None:
        if config is None:
            config = WebFallbackConfig()
        self.config = (
            config if isinstance(config, WebFallbackConfig) else WebFallbackConfig.model_validate(dict(config))
        )

    def _nodes(self) -> dict[str, Any]:
        cfg = self.config
        limits = cfg.limits
        policy_hash = _policy_hash(cfg.policy)

        def check_policy(state: WorkflowState) -> None:
            if state.notes.get("policy_sha256") != policy_hash:
                raise WorkflowError("policy_changed")

        async def corpus(state: WorkflowState, ctx: WorkflowContext) -> NodeResult:
            old_hash = state.notes.get("policy_sha256")
            if old_hash is not None and old_hash != policy_hash:
                raise WorkflowError("policy_changed")
            if old_hash is None:
                return NodeResult(next="corpus", notes={"policy_sha256": policy_hash})
            allowance_usd, allowance_calls = remaining_budget(state, limits)
            reserve = cfg.policy.max_results + 1
            web_allowed = cfg.policy.allows_call and allowance_calls >= reserve + 1
            inner_calls = allowance_calls - reserve if web_allowed else allowance_calls
            allowance = {
                "calls": inner_calls,
                "steps": max(0, limits.max_steps - state.step - 2),
                "wall_s": int(limits.max_wall_s - state.elapsed_s),
                "usd": str(allowance_usd),
            }
            inner_limits = limits.model_copy(
                update={
                    "max_model_calls": min(limits.max_model_calls, allowance["calls"]),
                    "max_steps": min(limits.max_steps, allowance["steps"]),
                    "max_wall_s": min(limits.max_wall_s, allowance["wall_s"]),
                    "max_usd": min(limits.max_usd, Decimal(allowance["usd"])),
                }
            )
            if allowance["calls"] < 1 or allowance["steps"] < 1 or allowance["wall_s"] < 1:
                exhausted_reason = (
                    "steps" if allowance["steps"] < 1 else ("time" if allowance["wall_s"] < 1 else "model_calls")
                )
                return NodeResult(
                    next=None,
                    notes={
                        "policy_sha256": policy_hash,
                        "inner_status": "budget_exhausted",
                        "inner_reason": exhausted_reason,
                        "web_decision": WebDecision(reason="disabled").model_dump_json(),
                        "web_reason": "budget",
                    },
                    output=_abstain_output("budget_exhausted"),
                )
            crag = CorrectiveRagWorkflow(CragConfig(limits=inner_limits))
            services = ctx.services
            common = {
                "retriever": services["retriever"],
                "answer_service": services["answer_service"],
                "prompts": services["prompts"],
                "index_version": services["index_version"],
                "answer_config": services["answer_config"],
                "technique_version": services["technique_version"],
                "chat": ctx.chat,
                "ledger": UsageLedger(),
                "checkpointer": services["checkpointer"],
            }
            inner_run_id = str(uuid.uuid5(uuid.UUID(state.run_id), "R29"))
            try:
                inner = await crag.resume(ctx.scope, inner_run_id, **common)
            except WorkflowError as exc:
                if exc.code != "checkpoint_not_found":
                    raise
                inner = await crag.answer(ctx.scope, state.question, run_id=inner_run_id, **common)

            notes: dict[str, Any] = {
                "policy_sha256": policy_hash,
                "inner_trace": json.dumps(inner.trace, separators=(",", ":"), default=str),
                "inner_allowance": json.dumps(allowance, separators=(",", ":")),
                "calls_inner": inner.trace["model_calls"],
            }
            if inner.workflow_status in ("budget_exhausted", "no_progress"):
                notes["inner_status"] = inner.workflow_status
                notes["inner_reason"] = inner.exit_reason

            if inner.status == "answered":
                notes["web_decision"] = WebDecision(reason="disabled").model_dump_json()
                notes["web_reason"] = "not_needed"
                return NodeResult(next=None, notes=notes, output=_inner_output(inner))
            if inner.reason != "no_relevant_evidence":
                notes["web_decision"] = WebDecision(reason="disabled").model_dump_json()
                notes["web_reason"] = "not_needed"
                return NodeResult(next=None, notes=notes, output=_inner_output(inner))
            if not cfg.policy.web_fallback:
                notes["web_decision"] = WebDecision(reason="disabled").model_dump_json()
                return NodeResult(
                    next=None,
                    notes={**notes, "web_reason": "disabled"},
                    output=_inner_output(inner),
                )
            if cfg.policy.mode != "enriched":
                notes["web_decision"] = WebDecision(reason="source_only").model_dump_json()
                return NodeResult(
                    next=None,
                    notes={**notes, "web_reason": "source_only"},
                    output=_inner_output(inner),
                )
            if not web_allowed:
                notes["web_decision"] = WebDecision(reason="disabled").model_dump_json()
                return NodeResult(
                    next=None,
                    notes={**notes, "web_reason": "budget"},
                    output=_inner_output(inner),
                )
            return NodeResult(next="web", notes=notes)

        async def web(state: WorkflowState, ctx: WorkflowContext) -> NodeResult:
            check_policy(state)
            gate = WebGate(ctx.services["web_search"], cfg.policy)
            decision, results = await gate.search(state.question)
            grades: list[list[str]] = []
            grader_calls = 0
            relevant = []
            if decision.reason == "query_too_private":
                reason = "web_query_too_private"
                answer = _web_abstain(reason)
            elif decision.reason == "error":
                reason = "web_error"
                answer = _web_abstain(reason)
            elif decision.reason == "no_adapter":
                reason = "web_error"
                answer = _web_abstain(reason)
            elif not results:
                reason = "no_web_results"
                answer = _web_abstain(reason)
            else:
                from rag_foundry_answering.web_answer import build_sources

                sources = build_sources(results)
                for source, snippet in sources:
                    payload = {"question": state.question, "passage": f"{source.title}\n{snippet}"}
                    try:
                        data, _ = await call_json(
                            ctx.chat,
                            system=CRAG_GRADE_SYSTEM_V1,
                            payload=payload,
                            schema=GRADE_SCHEMA,
                            max_output_tokens=cfg.grader_tokens,
                            temperature=0.0,
                        )
                    except Exception as exc:
                        from rag_foundry_domain.errors import QueryTransformError

                        if not isinstance(exc, QueryTransformError) or exc.code != "invalid_model_output":
                            raise
                        label = "irrelevant"
                    else:
                        label = data.get("label") if set(data) == {"label"} else None
                        if not isinstance(label, str) or label not in GRADE_LABELS:
                            label = "irrelevant"
                    grader_calls += 1
                    grades.append([source.id, label])
                    if label == "relevant":
                        relevant.append((source, snippet))
                if not relevant:
                    reason = "no_relevant_web_evidence"
                    answer = _web_abstain(reason)
                else:
                    answer = await WebAnswerGenerator().answer(state.question, relevant, chat=ctx.chat)
                    reason = "public_web" if answer.status == "answered" else "no_relevant_web_evidence"
                    if reason != "public_web":
                        answer = answer.model_copy(update={"reason": reason})

            web_output = _web_output(reason, answer)
            all_calls = _count(state, _WEB_GRADE_CALLS) + grader_calls
            return NodeResult(
                next=None,
                notes={
                    "web_decision": decision.model_dump_json(),
                    "web_grades": json.dumps(grades, separators=(",", ":")),
                    _WEB_GRADE_CALLS: all_calls,
                    "calls_web_generator": _count(state, "calls_web_generator") + (1 if relevant else 0),
                    "web_reason": reason,
                },
                output=web_output,
            )

        return {"corpus": corpus, "web": web}

    def _runner(self, checkpointer: BaseCheckpointSaver) -> GraphRunner:
        return GraphRunner(
            self.manifest.technique_id,
            self.manifest.version,
            self._nodes(),
            "corpus",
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
        web_search: WebSearch | None,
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
            "web_search": web_search,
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
        web_search: WebSearch | None = None,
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
                retriever,
                answer_service,
                prompts,
                index_version,
                answer_config,
                technique_version,
                ledger,
                saver,
                web_search,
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
        web_search: WebSearch | None = None,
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
                web_search,
            ),
        )
        return self._finish(state)

    def _finish(self, state: WorkflowState) -> WorkflowAnswer:
        policy_hash = _policy_hash(self.config.policy)
        stored_hash = state.notes.get("policy_sha256")
        if stored_hash is not None and stored_hash != policy_hash:
            raise WorkflowError("policy_changed")
        inner_raw = state.notes.get("inner_trace")
        decision_raw = state.notes.get("web_decision")
        grades_raw = state.notes.get("web_grades")
        web_raw = state.output.get("web_json") if state.output is not None else None
        web = WebAnswer.model_validate_json(web_raw) if isinstance(web_raw, str) else None
        web_trace = json.loads(decision_raw) if isinstance(decision_raw, str) else None
        terminal_web_reason = state.notes.get("web_reason")
        if isinstance(web_trace, dict) and isinstance(terminal_web_reason, str):
            web_trace["outcome"] = terminal_web_reason
        trace = {
            "technique_id": "R44",
            "fidelity": "adaptation",
            "inner": json.loads(inner_raw) if isinstance(inner_raw, str) else None,
            "web": web_trace,
            "grades": json.loads(grades_raw) if isinstance(grades_raw, str) else [],
            "calls_by_role": {
                "inner": _count(state, "calls_inner"),
                "web_grader": _count(state, _WEB_GRADE_CALLS),
                "web_generator": _count(state, "calls_web_generator"),
            },
            "prompt_sha256": {
                "web_grader": CRAG_GRADE_PROMPT_SHA256,
                "web_generator": hashlib.sha256(WEB_ANSWER_SYSTEM_V1.encode("utf-8")).hexdigest(),
            },
            "policy_sha256": stored_hash or policy_hash,
            "model_calls": state.model_calls,
            "steps": state.step,
            "exit_status": state.status,
            "exit_reason": state.exit_reason,
        }
        if state.output is not None:
            raw = state.output.get("response_json")
            response = None
            if web is None and isinstance(raw, str):
                from rag_foundry_contracts.runs import RunResponse

                response = RunResponse.model_validate_json(raw)
            reduced: dict[str, Any] = {}
            if web is None and "answer" in state.output:
                reduced = {
                    "answer": state.output["answer"],
                    "citation_anchor_ids": tuple(state.output.get("citation_anchor_ids", [])),
                }
            return WorkflowAnswer(
                status=state.output["answer_status"],
                reason=state.output.get("reason"),
                response=response,
                web=web,
                **reduced,
                workflow_status=state.status,
                exit_reason=state.exit_reason,
                trace=trace,
            )
        reason = "budget_exhausted" if state.status == "budget_exhausted" else "no_relevant_evidence"
        return WorkflowAnswer(
            status="abstained",
            reason=reason,
            workflow_status=state.status,
            exit_reason=state.exit_reason,
            trace=trace,
        )


def _inner_output(inner: WorkflowAnswer) -> dict[str, Any]:
    if inner.response is not None:
        return _stored_output(inner.response)
    if inner.answer is not None:
        return {
            "answer_status": inner.status,
            "reason": inner.reason,
            "response_json": None,
            "answer": inner.answer,
            "citation_anchor_ids": list(inner.citation_anchor_ids),
        }
    return _abstain_output(inner.reason or "no_relevant_evidence")


def _web_output(reason: str, answer: WebAnswer) -> dict[str, Any]:
    status = answer.status
    output_reason = "public_web" if status == "answered" else reason
    return {
        "answer_status": status,
        "reason": output_reason,
        "response_json": None,
        "web_json": answer.model_dump_json(),
    }
