"""Bounded LangGraph runner: guards around every node, checkpoints, scope-checked resume (ADR-0023).

Graph state is `{"wf": <WorkflowState JSON>}` and nothing else. Per-run objects (chat model, services, cancel
event) travel in the LangGraph run context, never in state. Our own tracer is the only tracing path: every graph
call runs with LangSmith tracing disabled, whatever the environment says.
"""

import asyncio
import contextlib
import importlib
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith.run_helpers import tracing_context
from pydantic import SecretStr, ValidationError
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_providers.budget import BudgetedChatModel, RunBudget
from rag_foundry_providers.errors import BudgetExceededError
from rag_foundry_providers.ports import ChatModel

from rag_foundry_workflows import guards
from rag_foundry_workflows.state import (
    EvidenceRef,
    WorkflowLimits,
    WorkflowState,
    canonical_uuid,
    thread_id,
)

_NODE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


@dataclass(frozen=True)
class NodeResult:
    """What a node returns. `next=None` ends the run as completed."""

    next: str | None
    notes: dict[str, Any] = field(default_factory=dict)
    new_queries: tuple[str, ...] = ()
    new_evidence: tuple[EvidenceRef, ...] = ()
    starts_round: bool = False
    progress_check: bool = False
    output: dict[str, Any] | None = None


@dataclass
class WorkflowContext:
    """Per-run objects. Never stored in the graph state or the checkpoint."""

    scope: Scope
    chat: BudgetedChatModel | None
    services: Mapping[str, Any]
    cancel: asyncio.Event
    budget: RunBudget = field(default_factory=lambda: RunBudget(Decimal(0), 0))
    mark: float = 0.0


Node = Callable[[WorkflowState, WorkflowContext], Awaitable[NodeResult]]


class _GraphState(TypedDict):
    wf: dict[str, Any]


@contextlib.asynccontextmanager
async def sqlite_checkpointer(path: str | Path) -> AsyncIterator[AsyncSqliteSaver]:
    """An AsyncSqliteSaver on `path` with the no-pickle serializer. The caller owns the file."""
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        saver.serde = JsonPlusSerializer(pickle_fallback=False)
        yield saver


@contextlib.asynccontextmanager
async def postgres_checkpointer(dsn: SecretStr) -> AsyncIterator[Any]:
    """Open a Postgres checkpointer with JSON serialization.

    ``setup()`` creates and migrates LangGraph's own tables. Those tables must live in a
    schema or database that application migrations do not own; Alembic must not manage them.
    """
    try:
        postgres_module = importlib.import_module("langgraph.checkpoint.postgres.aio")
    except ModuleNotFoundError as exc:
        if exc.name and (
            exc.name == "langgraph.checkpoint.postgres"
            or exc.name.startswith("langgraph.checkpoint.postgres.")
            or exc.name == "psycopg"
            or exc.name.startswith("psycopg.")
            or exc.name == "psycopg_pool"
            or exc.name.startswith("psycopg_pool.")
        ):
            raise WorkflowError("checkpointer_unavailable") from None
        raise

    conninfo = dsn.get_secret_value().replace("postgresql+psycopg://", "postgresql://", 1)
    initialized = False
    try:
        async with postgres_module.AsyncPostgresSaver.from_conn_string(
            conninfo,
            serde=JsonPlusSerializer(pickle_fallback=False),
        ) as saver:
            try:
                await saver.setup()
            except Exception:
                raise WorkflowError("checkpointer_unavailable") from None
            initialized = True
            yield saver
    except Exception:
        if not initialized:
            # Driver errors can include the connection string. Keep credentials out of errors.
            raise WorkflowError("checkpointer_unavailable") from None
        raise


def memory_checkpointer() -> BaseCheckpointSaver:
    from langgraph.checkpoint.memory import InMemorySaver

    return InMemorySaver(serde=JsonPlusSerializer(pickle_fallback=False))


def _with(state: WorkflowState, **updates: Any) -> WorkflowState:
    return WorkflowState.model_validate({**state.model_dump(), **updates})


def _node_error(exc: BaseException) -> WorkflowError:
    error = WorkflowError("node_error")
    error.exit_reason = guards.safe_reason(getattr(exc, "code", None))  # type: ignore[attr-defined]
    return error


def _terminal(state: WorkflowState) -> bool:
    return state.status != "running"


class GraphRunner:
    def __init__(
        self,
        workflow_id: str,
        workflow_version: str,
        nodes: Mapping[str, Node],
        start: str,
        limits: WorkflowLimits,
        checkpointer: BaseCheckpointSaver,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if start not in nodes:
            raise WorkflowError("unknown_node")
        if not all(_NODE_RE.match(name) for name in nodes):
            raise WorkflowError("unknown_node")
        self.workflow_id = workflow_id
        self.workflow_version = workflow_version
        self.limits = limits
        self._nodes = dict(nodes)
        self._start = start
        self._clock = clock
        self._checkpointer = checkpointer
        self._graph = self._build()

    # ---- graph -----------------------------------------------------------------------------------------------

    def _build(self) -> Any:
        graph = StateGraph(_GraphState, context_schema=WorkflowContext)
        for name, fn in self._nodes.items():
            graph.add_node(name, self._wrap(name, fn))
        graph.add_edge(START, self._start)
        path_map: dict[str, str] = {name: name for name in self._nodes}
        path_map[END] = END
        for name in self._nodes:
            graph.add_conditional_edges(name, self._route, path_map)
        return graph.compile(checkpointer=self._checkpointer)

    @staticmethod
    def _route(state: _GraphState) -> str:
        wf = state["wf"]
        if wf.get("status") != "running" or wf.get("node") is None:
            return END
        return str(wf["node"])

    def _wrap(self, name: str, fn: Node) -> Callable[[_GraphState, Runtime[WorkflowContext]], Awaitable[_GraphState]]:
        limits = self.limits

        async def run_node(graph_state: _GraphState, runtime: Runtime[WorkflowContext]) -> _GraphState:
            # LangGraph persists repr(exception) of a failing node in the checkpoint writes. Raise only a
            # content-free WorkflowError from inside the graph so no exception text reaches the checkpoint; it
            # still propagates, so the last good checkpoint and the pending node are kept (resumable).
            try:
                return await step(graph_state, runtime.context)
            except WorkflowError:
                raise
            except Exception as exc:
                raise _node_error(exc) from None

        async def step(graph_state: _GraphState, ctx: WorkflowContext) -> _GraphState:
            try:
                state = WorkflowState.from_json(graph_state["wf"])
            except ValidationError as exc:
                raise WorkflowError("invalid_state") from exc
            if _terminal(state):
                return {"wf": state.to_json()}

            now = self._clock()
            elapsed = state.elapsed_s + max(0.0, now - ctx.mark)
            ctx.mark = now
            stop = guards.pre_node(state, limits, elapsed_s=elapsed, cancelled=ctx.cancel.is_set())
            if stop is not None:
                return {"wf": _with(state, status=stop[0], exit_reason=stop[1], elapsed_s=elapsed, node=None).to_json()}

            before = ctx.budget.snapshot()

            def delta() -> dict[str, Any]:
                after = ctx.budget.snapshot()
                return {
                    "spent_usd": state.spent_usd + (after.spent_usd - before.spent_usd),
                    "model_calls": state.model_calls + (after.calls - before.calls),
                }

            remaining = max(0.0, limits.max_wall_s - elapsed)
            try:
                result = await asyncio.wait_for(fn(state, ctx), timeout=remaining)
            except TimeoutError:
                now = self._clock()
                done = {
                    "status": "budget_exhausted",
                    "exit_reason": "time",
                    "node": None,
                    "elapsed_s": max(float(limits.max_wall_s), elapsed + max(0.0, now - ctx.mark)),
                    **delta(),
                }
                ctx.mark = now
                return {"wf": _with(state, **done).to_json()}
            except BudgetExceededError as exc:
                now = self._clock()
                done = {
                    "status": "budget_exhausted",
                    "exit_reason": guards.safe_reason(exc.limit),
                    "node": None,
                    "elapsed_s": elapsed + max(0.0, now - ctx.mark),
                    **delta(),
                }
                ctx.mark = now
                return {"wf": _with(state, **done).to_json()}

            if not isinstance(result, NodeResult):
                raise WorkflowError("node_error")
            if result.next is not None and result.next not in self._nodes:
                raise WorkflowError("unknown_node")

            new_state, exit_ = guards.post_node(
                state,
                starts_round=result.starts_round,
                new_queries=result.new_queries,
                new_evidence=result.new_evidence,
                progress_check=result.progress_check,
                limits=limits,
            )
            now = self._clock()
            updates: dict[str, Any] = {
                "elapsed_s": elapsed + max(0.0, now - ctx.mark),
                "notes": {**state.notes, **result.notes},
                "node": None if exit_ is not None else result.next,
                **delta(),
            }
            ctx.mark = now
            if result.output is not None:
                updates["output"] = result.output
            if exit_ is None and result.next is None:
                updates["status"] = "completed"
            return {"wf": _with(new_state, **updates).to_json()}

        return run_node

    # ---- public API ------------------------------------------------------------------------------------------

    def _config(self, scope: Scope, run_id: str) -> dict[str, Any]:
        return {
            "configurable": {"thread_id": thread_id(scope, run_id)},
            "recursion_limit": self.limits.max_steps + 2,
        }

    def _context(
        self,
        scope: Scope,
        state: WorkflowState | None,
        chat: ChatModel | None,
        services: Mapping[str, Any] | None,
        cancel: asyncio.Event | None,
    ) -> WorkflowContext:
        if state is None:
            usd, calls = self.limits.max_usd, self.limits.max_model_calls
        else:
            usd, calls = guards.remaining_budget(state, self.limits)
        budget = RunBudget(usd, calls)
        budgeted = (
            BudgetedChatModel(chat, budget, default_max_output_tokens=self.limits.max_output_tokens)
            if chat is not None
            else None
        )
        return WorkflowContext(
            scope=scope,
            chat=budgeted,
            services=dict(services or {}),
            cancel=cancel if cancel is not None else asyncio.Event(),
            budget=budget,
            mark=self._clock(),
        )

    async def _charge_failure(self, config: dict[str, Any], ctx: WorkflowContext, base: WorkflowState | None) -> None:
        """Book spend the budget recorded but the checkpoint does not hold (a node that raised after a model call).

        The update is written `as_node` the pending node, so `.next` stays on it and a resume re-runs only that node.
        Best effort: a failure here never hides the node error.
        """
        try:
            stored, pending = await self._stored(config)
            if stored is None or len(pending) != 1:
                return
            snap = ctx.budget.snapshot()
            calls = (base.model_calls if base else 0) + snap.calls
            usd = (base.spent_usd if base else Decimal(0)) + snap.spent_usd
            elapsed = stored.elapsed_s + max(0.0, self._clock() - ctx.mark)
            # A failed attempt is a step, so max_steps also stops a node that keeps raising without spending.
            charged = _with(
                stored,
                step=stored.step + 1,
                model_calls=max(stored.model_calls, calls),
                spent_usd=max(stored.spent_usd, usd),
                elapsed_s=max(stored.elapsed_s, elapsed),
            )
            await self._graph.aupdate_state(config, {"wf": charged.to_json()}, as_node=pending[0])
        except Exception:  # noqa: BLE001
            return

    async def _invoke(
        self,
        payload: Any,
        config: dict[str, Any],
        ctx: WorkflowContext,
        base: WorkflowState | None = None,
    ) -> WorkflowState:
        try:
            with tracing_context(enabled=False):
                out = await self._graph.ainvoke(payload, config, context=ctx)
        except Exception as exc:
            await self._charge_failure(config, ctx, base)
            if isinstance(exc, WorkflowError):
                raise
            raise _node_error(exc) from None
        try:
            return WorkflowState.from_json(out["wf"])
        except (ValidationError, KeyError, TypeError) as exc:
            raise WorkflowError("invalid_state") from exc

    async def _stored(self, config: dict[str, Any]) -> tuple[WorkflowState | None, tuple[str, ...]]:
        snap = await self._graph.aget_state(config)
        values = snap.values or {}
        if "wf" not in values:
            return None, ()
        try:
            return WorkflowState.from_json(values["wf"]), tuple(snap.next)
        except ValidationError as exc:
            raise WorkflowError("invalid_state") from exc

    async def run(
        self,
        scope: Scope,
        *,
        run_id: str,
        question: str,
        chat: ChatModel | None = None,
        services: Mapping[str, Any] | None = None,
        cancel: asyncio.Event | None = None,
    ) -> WorkflowState:
        canonical_uuid(run_id)
        config = self._config(scope, run_id)
        existing, _ = await self._stored(config)
        if existing is not None:
            raise WorkflowError("invalid_state")  # the run already exists: use resume
        try:
            state = WorkflowState(
                run_id=run_id,
                workflow_id=self.workflow_id,
                workflow_version=self.workflow_version,
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                question=question,
                node=self._start,
            )
        except ValidationError as exc:
            raise WorkflowError("invalid_state") from exc
        ctx = self._context(scope, None, chat, services, cancel)
        return await self._invoke({"wf": state.to_json()}, config, ctx)

    async def resume(
        self,
        scope: Scope,
        *,
        run_id: str,
        chat: ChatModel | None = None,
        services: Mapping[str, Any] | None = None,
        cancel: asyncio.Event | None = None,
    ) -> WorkflowState:
        config = self._config(scope, run_id)  # thread id is scope-built: another tenant's run is simply not found
        state, pending = await self._stored(config)
        if state is None:
            raise WorkflowError("checkpoint_not_found")
        if state.tenant_id != scope.tenant_id or state.project_id != scope.project_id:
            raise WorkflowError("scope_mismatch")
        if state.workflow_id != self.workflow_id or state.workflow_version != self.workflow_version:
            raise WorkflowError("workflow_mismatch")
        if _terminal(state) and not pending:
            return state
        ctx = self._context(scope, state, chat, services, cancel)
        return await self._invoke(None, config, ctx, state)
