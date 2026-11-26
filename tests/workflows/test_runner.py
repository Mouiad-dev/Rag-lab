"""GraphRunner: guards around every node, crash and resume, scope checks, no secrets or pickle on disk."""

import asyncio
import sqlite3
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_providers import ChatMessage, ChatRequest, FakeChatModel, fake_chat_profile
from rag_foundry_providers.capabilities import Capabilities, ModelKind, ModelProfile
from rag_foundry_workflows import (
    GraphRunner,
    NodeResult,
    WorkflowContext,
    WorkflowLimits,
    WorkflowState,
    memory_checkpointer,
    sqlite_checkpointer,
)

REQ = ChatRequest(messages=(ChatMessage(role="user", content="hello there"),))
CANARY = "s3cr3t-canary"


def _scope() -> Scope:
    return Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))


def _run_id() -> str:
    return str(uuid.uuid4())


def _paid_profile(pid: str = "paid-fake") -> ModelProfile:
    return ModelProfile(
        id=pid,
        provider="fake",
        model="paid-fake-v1",
        kind=ModelKind.CHAT,
        capabilities=Capabilities(streaming=True, tool_calling=False, structured_output=False, local=False),
        cost_per_mtok_in=Decimal(1000),
        cost_per_mtok_out=Decimal(1000),
    )


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


async def _chat(ctx: WorkflowContext) -> None:
    assert ctx.chat is not None
    await ctx.chat.complete(REQ)


def _runner(nodes, limits=None, saver=None, clock=None, version="1.0.0", start="a") -> GraphRunner:
    return GraphRunner(
        "R29",
        version,
        nodes,
        start,
        limits or WorkflowLimits(),
        saver if saver is not None else memory_checkpointer(),
        **({"clock": clock} if clock else {}),
    )


def _go(runner: GraphRunner, scope: Scope, run_id: str, **kw) -> WorkflowState:
    kw.setdefault("chat", FakeChatModel(fake_chat_profile()))
    return asyncio.run(runner.run(scope, run_id=run_id, question="what is the leave policy?", **kw))


def _loop_nodes(**result_kw):
    async def a(state, ctx):
        return NodeResult(next="a", **result_kw)

    return {"a": a}


# ---- exits ---------------------------------------------------------------------------------------------------


def test_repeated_query_and_no_new_evidence() -> None:
    r = _runner(_loop_nodes(new_queries=("Same Query",)))
    state = _go(r, _scope(), _run_id())
    assert (state.status, state.exit_reason, state.step) == ("no_progress", "repeated_query", 2)

    r = _runner(_loop_nodes(progress_check=True))
    state = _go(r, _scope(), _run_id())
    assert (state.status, state.exit_reason, state.step) == ("no_progress", "no_new_evidence", 1)


def test_step_and_round_budgets() -> None:
    state = _go(_runner(_loop_nodes(), WorkflowLimits(max_steps=3)), _scope(), _run_id())
    assert (state.status, state.exit_reason, state.step) == ("budget_exhausted", "steps", 3)

    state = _go(_runner(_loop_nodes(starts_round=True), WorkflowLimits(max_rounds=2)), _scope(), _run_id())
    assert (state.status, state.exit_reason) == ("budget_exhausted", "rounds")


def test_time_budget_fake_clock_between_nodes() -> None:
    clock = FakeClock()

    async def a(state, ctx):
        clock.t += 5
        return NodeResult(next="a")

    state = _go(_runner({"a": a}, WorkflowLimits(max_wall_s=5), clock=clock), _scope(), _run_id())
    assert (state.status, state.exit_reason, state.step) == ("budget_exhausted", "time", 1)
    assert state.elapsed_s == 5


def test_time_budget_real_clock_wait_for() -> None:
    calls = []

    async def a(state, ctx):
        calls.append(1)
        await asyncio.sleep(5)
        return NodeResult(next=None)

    state = _go(_runner({"a": a}, WorkflowLimits(max_wall_s=1)), _scope(), _run_id())
    assert (state.status, state.exit_reason) == ("budget_exhausted", "time")
    assert state.elapsed_s >= 1
    assert calls == [1]


def test_model_call_budget_refuses_third_call() -> None:
    inner = FakeChatModel(fake_chat_profile())
    seen = []

    class Counting:
        profile = inner.profile

        async def complete(self, request):
            seen.append(1)
            return await inner.complete(request)

    async def a(state, ctx):
        await _chat(ctx)
        return NodeResult(next="a")

    state = _go(_runner({"a": a}, WorkflowLimits(max_model_calls=2)), _scope(), _run_id(), chat=Counting())
    assert (state.status, state.exit_reason) == ("budget_exhausted", "calls")
    assert state.model_calls == 2
    assert len(seen) == 2  # the third call was refused before any I/O


def test_usd_budget() -> None:
    async def a(state, ctx):
        await _chat(ctx)
        return NodeResult(next="a")

    chat = FakeChatModel(_paid_profile())
    state = _go(_runner({"a": a}, WorkflowLimits(max_usd=Decimal("0.01"))), _scope(), _run_id(), chat=chat)
    assert (state.status, state.exit_reason) == ("budget_exhausted", "usd")
    assert state.model_calls == 0
    assert state.spent_usd == 0


def test_cancel_mid_run() -> None:
    cancel = asyncio.Event()
    ran = []

    async def a(state, ctx):
        cancel.set()
        return NodeResult(next="b")

    async def b(state, ctx):
        ran.append(1)
        return NodeResult(next=None)

    state = _go(_runner({"a": a, "b": b}), _scope(), _run_id(), cancel=cancel)
    assert (state.status, state.exit_reason) == ("cancelled", "cancelled")
    assert ran == []


def test_completed_run_returns_output() -> None:
    async def a(state, ctx):
        return NodeResult(next=None, output={"answer": "ok"}, notes={"k": "v"})

    state = _go(_runner({"a": a}), _scope(), _run_id())
    assert (state.status, state.output, state.notes, state.step) == ("completed", {"answer": "ok"}, {"k": "v"}, 1)


# ---- crash and resume ----------------------------------------------------------------------------------------


def _crashy(counts: dict[str, int], clock: FakeClock | None = None):
    def tick(seconds: float) -> None:
        if clock is not None:
            clock.t += seconds

    async def a(state, ctx):
        counts["a"] += 1
        await _chat(ctx)
        tick(2)
        return NodeResult(next="b")

    async def b(state, ctx):
        counts["b"] += 1
        await _chat(ctx)  # a model call that is spent even when the node then raises
        tick(3)
        if counts["b"] == 1:
            raise RuntimeError(f"boom {CANARY}")
        return NodeResult(next="c")

    async def c(state, ctx):
        counts["c"] += 1
        await _chat(ctx)
        tick(1)
        return NodeResult(next=None, output={"done": True})

    return {"a": a, "b": b, "c": c}


def test_crash_then_resume_in_memory() -> None:
    counts = {"a": 0, "b": 0, "c": 0}
    saver = memory_checkpointer()
    clock = FakeClock()
    scope, rid = _scope(), _run_id()
    chat = FakeChatModel(fake_chat_profile())
    first = _runner(_crashy(counts, clock), saver=saver, clock=clock)
    with pytest.raises(WorkflowError) as info:
        _go(first, scope, rid, chat=chat)
    assert info.value.code == "node_error"
    assert info.value.exit_reason == "node_error"
    assert CANARY not in str(info.value)
    assert counts == {"a": 1, "b": 1, "c": 0}

    # The failed node's spend is booked into the checkpoint and the pending node is unchanged.
    snap = asyncio.run(first._graph.aget_state(first._config(scope, rid)))
    assert snap.next == ("b",)
    assert (snap.values["wf"]["model_calls"], snap.values["wf"]["step"]) == (
        2,
        2,
    )  # the failed attempt counts as a step
    assert snap.values["wf"]["elapsed_s"] == 5

    clock.t += 100  # downtime between crash and resume is not counted
    second = _runner(_crashy(counts, clock), saver=saver, clock=clock)
    state = asyncio.run(second.resume(scope, run_id=rid, chat=chat))
    assert counts == {"a": 1, "b": 2, "c": 1}  # completed nodes were not re-run
    assert (state.status, state.step, state.model_calls) == ("completed", 4, 4)
    assert state.elapsed_s == 2 + 3 + 3 + 1
    assert CANARY not in state.model_dump_json()


def test_crash_loop_stops_on_model_call_budget() -> None:
    saver = memory_checkpointer()
    scope, rid = _scope(), _run_id()
    chat = FakeChatModel(fake_chat_profile())
    calls = []

    async def a(state, ctx):
        calls.append(1)
        await _chat(ctx)
        raise RuntimeError("always")

    limits = WorkflowLimits(max_model_calls=3)
    runner = _runner({"a": a}, limits, saver=saver)
    with pytest.raises(WorkflowError):
        _go(runner, scope, rid, chat=chat)
    resumes = 0
    state = None
    while state is None and resumes < 10:
        resumes += 1
        try:
            state = asyncio.run(_runner({"a": a}, limits, saver=saver).resume(scope, run_id=rid, chat=chat))
        except WorkflowError:
            continue
    assert state is not None
    assert (state.status, state.exit_reason, state.model_calls) == ("budget_exhausted", "calls", 3)
    assert resumes == 3
    assert len(calls) == 4  # the fourth run of the node was refused its model call


def test_crash_loop_without_spend_stops_on_step_budget() -> None:
    saver = memory_checkpointer()
    scope, rid = _scope(), _run_id()
    runs = []

    async def a(state, ctx):
        runs.append(1)
        raise RuntimeError("always, no model call")

    limits = WorkflowLimits(max_steps=3)
    with pytest.raises(WorkflowError):
        _go(_runner({"a": a}, limits, saver=saver), scope, rid)
    resumes = 0
    state = None
    while state is None and resumes < 10:
        resumes += 1
        try:
            state = asyncio.run(_runner({"a": a}, limits, saver=saver).resume(scope, run_id=rid))
        except WorkflowError:
            continue
    assert state is not None
    assert (state.status, state.exit_reason, state.step, state.model_calls) == ("budget_exhausted", "steps", 3, 0)
    assert len(runs) == 3  # each failed attempt is a step; the fourth attempt is refused before the node runs


def test_resume_scope_mismatch_from_tampered_checkpoint() -> None:
    counts = {"a": 0, "b": 0, "c": 0}
    saver = memory_checkpointer()
    scope, rid = _scope(), _run_id()
    runner = _runner(_crashy(counts), saver=saver)
    with pytest.raises(WorkflowError):
        _go(runner, scope, rid)
    config = runner._config(scope, rid)
    stored = asyncio.run(runner._graph.aget_state(config)).values["wf"]
    asyncio.run(runner._graph.aupdate_state(config, {"wf": {**stored, "tenant_id": str(uuid.uuid4())}}, as_node="b"))
    with pytest.raises(WorkflowError) as info:
        asyncio.run(_runner(_crashy(counts), saver=saver).resume(scope, run_id=rid))
    assert info.value.code == "scope_mismatch"
    assert counts == {"a": 1, "b": 1, "c": 0}


def test_crash_then_resume_on_sqlite(tmp_path: Path) -> None:
    counts = {"a": 0, "b": 0, "c": 0}
    path = tmp_path / "cp.db"
    scope, rid = _scope(), _run_id()
    chat = FakeChatModel(fake_chat_profile(CANARY))
    service = type("Svc", (), {"api_key": CANARY})()

    async def first() -> None:
        async with sqlite_checkpointer(path) as saver:
            await _runner(_crashy(counts), saver=saver).run(
                scope, run_id=rid, question="q?", chat=chat, services={"svc": service}
            )

    async def second() -> WorkflowState:
        async with sqlite_checkpointer(path) as saver:
            return await _runner(_crashy(counts), saver=saver).resume(
                scope, run_id=rid, chat=chat, services={"svc": service}
            )

    with pytest.raises(WorkflowError):
        asyncio.run(first())
    assert counts == {"a": 1, "b": 1, "c": 0}
    state = asyncio.run(second())
    assert counts == {"a": 1, "b": 2, "c": 1}
    assert (state.status, state.step, state.model_calls) == ("completed", 4, 4)

    assert CANARY.encode() not in path.read_bytes()
    con = sqlite3.connect(path)
    try:
        for table in ("checkpoints", "writes"):
            types = {row[0] for row in con.execute(f"SELECT DISTINCT type FROM {table}")}
            assert types and types <= {"msgpack", "null", None}, (table, types)
    finally:
        con.close()


def test_resume_wrong_scope_and_version() -> None:
    counts = {"a": 0, "b": 0, "c": 0}
    saver = memory_checkpointer()
    scope, rid = _scope(), _run_id()
    with pytest.raises(WorkflowError):
        _go(_runner(_crashy(counts), saver=saver), scope, rid)
    chat = FakeChatModel(fake_chat_profile())

    other = _runner(_crashy(counts), saver=saver)
    with pytest.raises(WorkflowError) as info:
        asyncio.run(other.resume(_scope(), run_id=rid, chat=chat))
    assert info.value.code == "checkpoint_not_found"
    with pytest.raises(WorkflowError) as info:
        asyncio.run(other.resume(Scope(tenant_id=scope.tenant_id, project_id=str(uuid.uuid4())), run_id=rid))
    assert info.value.code == "checkpoint_not_found"

    newer = _runner(_crashy(counts), saver=saver, version="2.0.0")
    with pytest.raises(WorkflowError) as info:
        asyncio.run(newer.resume(scope, run_id=rid, chat=chat))
    assert info.value.code == "workflow_mismatch"
    assert counts == {"a": 1, "b": 1, "c": 0}


def test_run_twice_is_refused() -> None:
    saver = memory_checkpointer()
    scope, rid = _scope(), _run_id()

    async def a(state, ctx):
        return NodeResult(next=None)

    _go(_runner({"a": a}, saver=saver), scope, rid)
    with pytest.raises(WorkflowError) as info:
        _go(_runner({"a": a}, saver=saver), scope, rid)
    assert info.value.code == "invalid_state"


@pytest.mark.parametrize("kind", ["completed", "budget_exhausted"])
def test_resume_terminal_run_unchanged_without_node_call(kind: str) -> None:
    calls = []
    saver = memory_checkpointer()
    scope, rid = _scope(), _run_id()

    async def a(state, ctx):
        calls.append(1)
        return NodeResult(next=None if kind == "completed" else "a")

    limits = WorkflowLimits(max_steps=2)
    first = _go(_runner({"a": a}, limits, saver=saver), scope, rid)
    assert first.status == kind
    before = len(calls)
    again = asyncio.run(_runner({"a": a}, limits, saver=saver).resume(scope, run_id=rid))
    assert again == first
    assert len(calls) == before


def test_resume_after_spent_over_cap_gives_zero_budget() -> None:
    counts = {"a": 0, "b": 0, "c": 0}
    saver = memory_checkpointer()
    scope, rid = _scope(), _run_id()
    chat = FakeChatModel(_paid_profile())
    with pytest.raises(WorkflowError):
        _go(_runner(_crashy(counts), WorkflowLimits(max_usd=Decimal(10)), saver=saver), scope, rid, chat=chat)

    tight = _runner(_crashy(counts), WorkflowLimits(max_usd=Decimal("0.0001")), saver=saver)
    state = asyncio.run(tight.resume(scope, run_id=rid, chat=chat))
    assert state.spent_usd > Decimal("0.0001")
    assert (state.status, state.exit_reason) == ("budget_exhausted", "usd")
    assert counts == {"a": 1, "b": 2, "c": 0}  # b re-ran and its model call was refused


# ---- state hygiene -------------------------------------------------------------------------------------------


def test_non_json_in_state_fails_validation() -> None:
    with pytest.raises(ValidationError):
        WorkflowState(
            run_id=_run_id(),
            workflow_id="R29",
            workflow_version="1.0.0",
            tenant_id=str(uuid.uuid4()),
            project_id=str(uuid.uuid4()),
            question="q",
            notes={"x": object()},
        )

    async def a(state, ctx):
        return NodeResult(next=None, notes={"x": object()})

    with pytest.raises(WorkflowError) as info:
        _go(_runner({"a": a}), _scope(), _run_id())
    assert info.value.code == "node_error"


def test_unknown_next_node_is_an_error() -> None:
    async def a(state, ctx):
        return NodeResult(next="missing")

    with pytest.raises(WorkflowError) as info:
        _go(_runner({"a": a}), _scope(), _run_id())
    assert info.value.code == "unknown_node"


def test_langsmith_tracing_stays_off(monkeypatch: pytest.MonkeyPatch) -> None:
    import langsmith
    import langsmith.utils
    from langchain_core.runnables import RunnableLambda

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "placeholder-not-a-key")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")
    created: list[str] = []
    original = langsmith.Client.__init__

    def spy(self, *args, **kwargs):
        created.append("client")
        original(self, *args, **kwargs)

    monkeypatch.setattr(langsmith.Client, "__init__", spy)
    for name in ("create_run", "update_run", "multipart_ingest"):
        monkeypatch.setattr(langsmith.Client, name, lambda *a, _n=name, **k: created.append(_n), raising=False)
    seen: list[object] = []

    async def a(state, ctx):
        seen.append(langsmith.utils.tracing_is_enabled())
        await RunnableLambda(lambda x: x).ainvoke(1)
        return NodeResult(next=None)

    state = _go(_runner({"a": a}), _scope(), _run_id())
    assert state.status == "completed"
    assert seen == [False]
    assert created == []
