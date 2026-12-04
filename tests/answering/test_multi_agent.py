import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from _scripted_chat import ScriptedToolChatModel, tool_calls_reply
from pydantic import ValidationError
from rag_foundry_answering import multi_agent
from rag_foundry_answering.multi_agent import (
    SUPERVISOR_SYSTEM_V1,
    MultiAgentConfig,
    MultiAgentWorkflow,
    SpecialistSpec,
    _merge_results,
    _pack,
    _unpack,
    specialist_tool_schema,
    supervisor_available,
)
from rag_foundry_answering.multi_source import MULTI_ANSWER_SYSTEM_V1, ROUTE_SYSTEM_V1, SqlBinding
from rag_foundry_answering.sql_retrieval import SQL_PLAN_SYSTEM_V1
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_providers.ledger import UsageLedger
from rag_foundry_techniques.kinds import RetrievalResult, RetrievedChunk
from rag_foundry_tools.sql import SqliteReadonlySource
from rag_foundry_tools.tooling import (
    FunctionToolSource,
    InMemoryApprovalStore,
    ToolDescriptor,
    approving,
    schema_sha256,
)
from rag_foundry_workflows import WorkflowLimits, memory_checkpointer

_TOOLS_TESTS = str(Path(__file__).resolve().parents[1] / "tools")
if _TOOLS_TESTS not in sys.path:
    sys.path.insert(0, _TOOLS_TESTS)

from sql_support import CATALOG, SCOPE_A, SCOPE_B, _build  # noqa: E402

needs_extra = pytest.mark.skipif(not supervisor_available(), reason="optional extra rag-foundry-answering[multiagent]")

NOW = datetime(2026, 11, 28, tzinfo=UTC)
QUESTION = "What is the total amount for north and when did the office open?"
DOCS = {"id": "docs", "kind": "corpus", "description": "Internal documents"}
NORTH = {"id": "sales_north", "kind": "sql", "description": "Sales numbers, north region"}
SOUTH = {"id": "sales_south", "kind": "sql", "description": "Sales numbers, south region"}
AR_TEXT = "".join(chr(code) for code in range(0x0646, 0x0660)) * 200  # real Arabic letters, no source escapes
CALL_DOCS = ("docs", {"question": "When did the office open?"})
CALL_NORTH = ("sales_north", {"question": "Total amount for north"})
CALL_SOUTH = ("sales_south", {"question": "Total amount for south"})
DONE = ("DONE", "stop")


class _Corpus:
    def __init__(self, text="The north office opened in 2019."):
        self.text = text
        self.calls = 0

    async def retrieve(self, question):
        self.calls += 1
        hit = RetrievedChunk(
            chunk_id="c1",
            extraction_view_id="ev1",
            start=0,
            end=len(self.text),
            block_ids=("b1",),
            text=self.text,
            score=1.0,
            rank=1,
        )
        return RetrievalResult(technique_id="R01", grounding="corpus", index_version_id="iv-1", hits=(hit,))


def _plan(region):
    return {
        "view": "v_sales",
        "select": [{"agg": "sum", "column": "amount"}],
        "filters": [{"column": "region", "op": "=", "value": region}],
    }


def _chat(turns, *, abstain=()):
    """Supervisor turns are tool_calls_reply(...) or DONE; specialists answer from their evidence."""
    queue = list(turns)

    def respond(request):
        system = request.messages[0].content
        if system == SUPERVISOR_SYSTEM_V1:
            return queue.pop(0)
        payload = json.loads(request.messages[1].content)
        if system == ROUTE_SYSTEM_V1:
            first = payload["sources"][0]
            entry = {"id": first["id"], **({"args": {"query": "x"}} if "args_schema" in first else {})}
            return json.dumps({"sources": [entry]}), "stop"
        if system == SQL_PLAN_SYSTEM_V1:
            return json.dumps(_plan("south" if "south" in payload["question"] else "north")), "stop"
        assert system == MULTI_ANSWER_SYSTEM_V1
        item = payload["evidence"][0]
        if item["label"] in abstain:
            return "INSUFFICIENT_EVIDENCE", "stop"
        if item["source_type"] == "sql":
            return f"The total is {item['rows'][0][0]} [{item['id']}].", "stop"
        return f"{item['text']} [{item['id']}]", "stop"

    return ScriptedToolChatModel(respond)


def _config(*specialists, **kw):
    return MultiAgentConfig(specialists=specialists, **kw)


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "demo.db"
    _build(path)
    return SqliteReadonlySource(path, CATALOG, timeout_s=2, row_cap=200)


def _kw(source, chat, **extra):
    base = dict(
        chat=chat,
        ledger=UsageLedger(),
        retrievers={"docs": _Corpus()},
        sql={"sales_north": SqlBinding(source, CATALOG), "sales_south": SqlBinding(source, CATALOG)},
        clock=lambda: NOW,
        actor="user-1",
        checkpointer=memory_checkpointer(),
    )
    return {**base, **extra}


def _run(config, source, chat, *, scope=SCOPE_A, run_id=None, **extra):
    workflow = MultiAgentWorkflow(config)
    return asyncio.run(workflow.answer(scope, QUESTION, run_id=run_id, **_kw(source, chat, **extra)))


# ---- tests that need no supervisor package ----------------------------------------------------------------------


def test_sub_budgets_plus_supervisor_calls_must_fit_the_run_budget():
    ok = _config(DOCS, NORTH, max_subtasks=2, per_agent_calls=3, limits=WorkflowLimits(max_steps=4, max_model_calls=9))
    assert ok.max_subtasks == 2
    with pytest.raises(ValidationError):
        _config(DOCS, NORTH, max_subtasks=2, per_agent_calls=3, limits=WorkflowLimits(max_steps=4, max_model_calls=8))


@pytest.mark.parametrize(
    "bad",
    [
        {"max_subtasks": 0},
        {"max_subtasks": 4},
        {"per_agent_calls": 0},
        {"specialists": (DOCS, DOCS)},
        {"specialists": ({**DOCS, "description": "caf" + chr(0xE9)},)},
        {"specialists": ({**DOCS, "tool": "lookup"},)},
        {"specialists": ({"id": "t", "kind": "tool", "description": "x"},)},
        {"specialists": ({**DOCS, "kind": "web"},)},
    ],
)
def test_config_rejects_bad_values(bad):
    with pytest.raises(ValidationError):
        MultiAgentConfig.model_validate({"specialists": (DOCS,), **bad})


def test_specialist_tool_schema_takes_only_a_capped_question():
    schema = specialist_tool_schema()
    assert set(schema["properties"]) == {"question"} and schema["required"] == ["question"]
    assert schema["properties"]["question"]["maxLength"] == 500 and schema["additionalProperties"] is False
    assert not any(part in json.dumps(schema).lower() for part in ("scope", "tenant", "project", "actor"))
    assert SpecialistSpec(id="docs", kind="corpus", description="Internal documents").source().type == "corpus"


def test_chat_port_conversion_preserves_tool_calls_and_results():
    pytest.importorskip("langchain_core.messages")
    from langchain_core.messages import AIMessage, ToolMessage
    from rag_foundry_answering.chat_port_model import _convert

    assistant = _convert(
        AIMessage(
            content="",
            tool_calls=[{"name": "lookup", "args": {"query": "x"}, "id": "call_1", "type": "tool_call"}],
        )
    )
    result = _convert(ToolMessage(content="found", tool_call_id="call_1", name="lookup"))
    assert assistant.role == "assistant" and assistant.content == ""
    assert len(assistant.tool_calls) == 1
    assert assistant.tool_calls[0].id == "call_1"
    assert assistant.tool_calls[0].name == "lookup" and assistant.tool_calls[0].arguments == {"query": "x"}
    assert result.role == "tool" and result.content == "found"
    assert result.tool_call_id == "call_1" and result.tool_name == "lookup"


def test_chat_port_conversion_generates_an_id_for_idless_tool_calls():
    pytest.importorskip("langchain_core.messages")
    from langchain_core.messages import AIMessage
    from rag_foundry_answering.chat_port_model import _convert

    converted = _convert(
        AIMessage.model_construct(
            content="",
            tool_calls=[{"name": "lookup", "args": {"query": "x"}, "type": "tool_call"}],
        )
    )
    assert converted.tool_calls[0].id == "call_0"


def _result(index, specialist, status="answered", *, evidence=(), answer=None, failed=(), calls=3):
    return {
        "i": index,
        "specialist": specialist,
        "kind": "corpus",
        "sub_run_id": f"run:{index}",
        "status": status,
        "reason": None if status == "answered" else status,
        "calls": calls,
        "input_tokens": 10,
        "output_tokens": 5,
        "answer": answer,
        "evidence": list(evidence),
        "failed": list(failed),
        "trimmed": False,
    }


def _corpus_item(marker, text, label="docs"):
    return {
        "id": marker,
        "source_type": "corpus",
        "label": label,
        "tenant_id": SCOPE_A.tenant_id,
        "project_id": SCOPE_A.project_id,
        "text": text,
    }


def _sql_item(marker, label, column, value):
    return {
        "id": marker,
        "source_type": "sql",
        "label": label,
        "tenant_id": SCOPE_A.tenant_id,
        "project_id": SCOPE_A.project_id,
        "columns": [column],
        "rows": [[value]],
        "row_count": 1,
    }


def test_merge_renumbers_markers_and_keeps_every_item():
    results = [
        _result(0, "docs", evidence=[_corpus_item("S1", "Opened in 2019.")], answer="Opened in 2019 [S1]."),
        _result(1, "more", evidence=[_corpus_item("S1", "Staff are 12.", "more")], answer="Staff are 12 [S1]."),
        _result(2, "sales", evidence=[_sql_item("Q1", "sales", "sum_amount", 30)], answer="Total 30 [Q1]."),
    ]
    merged = _merge_results(results)
    multi = merged["multi"]
    assert merged["reason"] is None and merged["disagreements"] == [] and merged["warnings"] == []
    assert [item.id for item in multi.evidence] == ["S1", "S2", "Q1"]
    assert multi.answer == "Opened in 2019 [S1].\nStaff are 12 [S2].\nTotal 30 [Q1]."
    assert multi.sources_used == ("docs", "more", "sales")


def test_merge_conflicting_sql_numbers_abstain_and_are_recorded():
    results = [
        _result(0, "sales_north", evidence=[_sql_item("Q1", "sales_north", "sum_amount", 30)], answer="30 [Q1]."),
        _result(1, "sales_south", evidence=[_sql_item("Q1", "sales_south", "sum_amount", 5)], answer="5 [Q1]."),
    ]
    merged = _merge_results(results)
    assert merged["multi"] is None and merged["reason"] == "conflicting_evidence"
    assert merged["disagreements"] == ["conflicting_numbers:sum_amount"]


def test_merge_trimmed_citation_never_collides_with_a_renumbered_marker():
    first = _result(0, "docs", evidence=[_corpus_item("S1", "Opened in 2019.")], answer="Opened [S1] and 12 [S2].")
    first["trimmed"] = True  # its [S2] item was dropped when the result was stored
    second = _result(1, "more", evidence=[_corpus_item("S1", "Staff are 12.", "more")], answer="Staff are 12 [S1].")
    merged = _merge_results([first, second])
    assert merged["multi"] is not None and merged["multi"].answer == "Staff are 12 [S1]."
    assert [item.label for item in merged["multi"].evidence] == ["more"]
    assert "evidence_trimmed" in merged["warnings"] and "specialist_abstained" in merged["warnings"]
    assert merged["disagreements"] == ["specialist_abstained:docs"]
    assert [r["status"] for r in merged["results"]] == ["abstained", "answered"]


def test_merge_citing_an_id_the_specialist_does_not_hold_abstains():
    first = _result(0, "docs", evidence=[_corpus_item("S1", "Opened in 2019.")], answer="Opened [S1] and 12 [S2].")
    second = _result(1, "more", evidence=[_corpus_item("S1", "Staff are 12.", "more")], answer="Staff are 12 [S1].")
    merged = _merge_results([first, second])  # S2 would be a valid renumbered id of the second specialist
    assert merged["multi"] is None and merged["reason"] == "missing_citation"


def test_merge_equal_numbers_for_the_same_column_do_not_conflict():
    results = [
        _result(0, "a", evidence=[_sql_item("Q1", "a", "sum_amount", 30)], answer="30 [Q1]."),
        _result(1, "b", evidence=[_sql_item("Q1", "b", "sum_amount", 30)], answer="30 [Q1]."),
    ]
    assert _merge_results(results)["reason"] is None


def test_merge_answers_from_cited_evidence_when_another_specialist_abstained():
    results = [
        _result(0, "docs", evidence=[_corpus_item("S1", "Opened in 2019.")], answer="Opened in 2019 [S1]."),
        _result(1, "sales", "abstained"),
        _result(2, "other", "budget_exhausted"),
    ]
    merged = _merge_results(results)
    assert merged["multi"] is not None and merged["multi"].answer == "Opened in 2019 [S1]."
    assert merged["warnings"] == ["specialist_abstained"]
    assert merged["disagreements"] == ["specialist_abstained:sales", "specialist_abstained:other"]
    assert "specialist_abstained" in merged["multi"].warnings


def test_merge_runs_the_r35_answer_checks():
    item = [_corpus_item("S1", "Opened in 2019.")]
    assert _merge_results([_result(0, "docs", evidence=item, answer="Opened.")])["reason"] == "missing_citation"
    assert _merge_results([_result(0, "docs", evidence=item, answer="Opened [S9].")])["reason"] == "missing_citation"
    assert _merge_results([_result(0, "docs", evidence=item, answer="Opened 1999 [S1].")])["reason"] == (
        "unsupported_number"
    )
    assert _merge_results([_result(0, "docs", "abstained")])["reason"] == "no_evidence"
    assert _merge_results([])["reason"] == "no_evidence"
    assert _merge_results([{"status": "answered"}])["reason"] == "specialist_results_invalid"


def test_stored_results_round_trip_as_size_capped_ascii_pieces():
    big = _result(0, "docs", evidence=[_corpus_item("S1", AR_TEXT)], answer="x [S1]")
    small = _result(1, "sales", "abstained")
    pieces = _pack([big, small])
    assert len(pieces) > 3 and all(len(piece) <= 3600 and piece.isascii() for piece in pieces)
    assert _unpack(pieces) == [big, small]
    assert _unpack(["broken"]) is None and _unpack(["0|1|{}"]) is None


def test_registered_as_r36_workflow_adaptation():
    from rag_foundry_techniques import Fidelity, PluginKind

    manifest = MultiAgentWorkflow.manifest
    assert (manifest.technique_id, manifest.kind, manifest.fidelity) == (
        "R36",
        PluginKind.WORKFLOW,
        Fidelity.ADAPTATION,
    )


def test_without_the_extra_the_workflow_fails_explicitly(source, monkeypatch):
    monkeypatch.setattr(multi_agent, "supervisor_available", lambda: False)
    with pytest.raises(WorkflowError) as info:
        _run(_config(DOCS, NORTH), source, _chat([]))
    assert info.value.code == "tool_unavailable"


# ---- tests that build the real supervisor graph -----------------------------------------------------------------


@needs_extra
def test_two_part_question_runs_two_subtasks_and_cites_both(source):
    chat = _chat([tool_calls_reply(CALL_DOCS), tool_calls_reply(CALL_NORTH), DONE])
    config = _config(DOCS, NORTH)
    result = _run(config, source, chat)
    assert result.status == "answered" and result.multi is not None
    assert [(t.specialist, t.status) for t in result.subtasks] == [("docs", "answered"), ("sales_north", "answered")]
    assert {item.id for item in result.multi.evidence} == {"S1", "Q1"}
    assert "[S1]" in result.multi.answer and "[Q1]" in result.multi.answer and "30" in result.multi.answer
    assert result.disagreements == () and result.trace["handoffs"] == 2
    assert result.trace["calls_by_role"]["supervisor"] == 2 and result.trace["calls_by_role"]["merge"] == 0
    assert result.trace["model_calls"] == len(chat.requests) <= config.limits.max_model_calls
    assert all(t.input_tokens > 0 and t.calls > 0 for t in result.subtasks)
    # the supervisor sees tools whose schema is only `question`; it is told which subtasks are done by status only
    supervisor = [r for r in chat.requests if r.messages[0].content == SUPERVISOR_SYSTEM_V1]
    assert len(supervisor) == 2 and {tool.name for tool in supervisor[0].tools} == {"docs", "sales_north"}
    for tool in supervisor[0].tools:
        assert set(tool.parameters_schema["properties"]) == {"question"}
        assert not any(p in json.dumps(tool.parameters_schema).lower() for p in ("scope", "tenant", "project", "actor"))
    second = json.loads(supervisor[1].messages[1].content)
    assert second["done"] == [{"specialist": "docs", "status": "answered"}]
    assert not any("2019" in m.content for r in supervisor for m in r.messages[1:])


@needs_extra
@pytest.mark.parametrize(
    "turns",
    [
        [tool_calls_reply(CALL_DOCS, CALL_NORTH, CALL_DOCS, CALL_NORTH)],  # four handoffs
        [tool_calls_reply(CALL_DOCS, CALL_NORTH, CALL_DOCS)],  # three handoffs in one turn, max_subtasks=2
        [tool_calls_reply(("shell", {"question": "x"}))],  # unknown specialist tool
        [tool_calls_reply(("docs", {"question": "x", "tenant_id": "other"}))],
        [tool_calls_reply(("docs", {"question": "x", "scope": {"project_id": "p"}}))],
        [tool_calls_reply(("docs", {"question": "x", "actor": "root"}))],
        [tool_calls_reply(("docs", {"question": "x", "metadata": {"Project": "p"}}))],
        [tool_calls_reply(("docs", {}))],
    ],
)
def test_bad_plans_abstain_plan_invalid(source, turns):
    chat = _chat(turns)
    result = _run(_config(DOCS, NORTH, max_subtasks=2), source, chat)
    assert result.status == "abstained" and result.reason == "plan_invalid" and result.multi is None
    assert "plan_invalid" in result.trace["codes"]


@needs_extra
def test_a_call_that_adds_a_scope_key_never_reaches_a_specialist(source):
    corpus = _Corpus()
    chat = _chat([tool_calls_reply(("docs", {"question": "x", "tenant_id": "other"}))])
    result = _run(_config(DOCS, NORTH), source, chat, retrievers={"docs": corpus})
    assert result.reason == "plan_invalid" and corpus.calls == 0
    assert not [r for r in chat.requests if r.messages[0].content == ROUTE_SYSTEM_V1]


@needs_extra
def test_one_specialist_exhausting_its_sub_budget_does_not_stop_the_others(source):
    chat = _chat([tool_calls_reply(CALL_NORTH), tool_calls_reply(CALL_DOCS), DONE])
    config = _config(DOCS, NORTH, per_agent_calls=2)
    result = _run(config, source, chat)
    statuses = {t.specialist: (t.status, t.calls) for t in result.subtasks}
    assert statuses == {"sales_north": ("budget_exhausted", 2), "docs": ("answered", 2)}
    assert result.status == "answered" and "specialist_abstained" in result.warnings
    assert "specialist_abstained:sales_north" in result.disagreements
    assert result.trace["model_calls"] == len(chat.requests) <= config.limits.max_model_calls


@needs_extra
def test_conflicting_specialist_numbers_abstain_and_are_recorded(source):
    chat = _chat([tool_calls_reply(CALL_NORTH), tool_calls_reply(CALL_SOUTH), DONE])
    result = _run(_config(NORTH, SOUTH), source, chat)
    assert result.status == "abstained" and result.reason == "conflicting_evidence" and result.multi is None
    assert [d for d in result.disagreements if d.startswith("conflicting_numbers:")]
    assert result.trace["disagreements"] == list(result.disagreements)
    assert [t.status for t in result.subtasks] == ["answered", "answered"]


@needs_extra
def test_one_specialist_abstains_the_other_answers_with_a_warning(source):
    chat = _chat([tool_calls_reply(CALL_DOCS), tool_calls_reply(CALL_NORTH), DONE], abstain=("sales_north",))
    result = _run(_config(DOCS, NORTH), source, chat)
    assert result.status == "answered" and result.multi.answer.endswith("[S1]")
    assert "specialist_abstained" in result.warnings and "specialist_abstained" in result.multi.warnings
    assert [t.status for t in result.subtasks] == ["answered", "abstained"]


@needs_extra
def test_supervisor_calls_count_against_the_run_budget(source):
    limits = WorkflowLimits(max_steps=4, max_rounds=0, max_model_calls=6)
    config = _config(DOCS, NORTH, max_subtasks=1, per_agent_calls=3, limits=limits)
    chat = _chat([tool_calls_reply(CALL_DOCS, CALL_NORTH), DONE])
    result = _run(config, source, chat)
    assert result.trace["model_calls"] == len(chat.requests) <= 6
    assert result.reason == "plan_invalid"  # two handoffs in one turn is more than max_subtasks=1


@needs_extra
def test_crash_after_the_first_specialist_resumes_without_rerunning_it(source):
    cp = memory_checkpointer()
    run_id = "99999999-9999-4999-8999-999999999999"
    config = _config(DOCS, NORTH)
    workflow = MultiAgentWorkflow(config)
    reference = _run(config, source, _chat([tool_calls_reply(CALL_DOCS), tool_calls_reply(CALL_NORTH), DONE]))

    first_corpus = _Corpus()
    turns = [tool_calls_reply(CALL_DOCS)]
    inner = _chat(turns)

    def respond(request):
        if request.messages[0].content == SUPERVISOR_SYSTEM_V1 and not turns:
            raise RuntimeError("crash while routing the second subtask")
        return inner.responder(request)

    crashing = ScriptedToolChatModel(respond)
    ledger = UsageLedger()
    kw = dict(ledger=ledger, checkpointer=cp)
    with pytest.raises(WorkflowError):
        asyncio.run(
            workflow.answer(
                SCOPE_A, QUESTION, run_id=run_id, **_kw(source, crashing, retrievers={"docs": first_corpus}, **kw)
            )
        )
    assert first_corpus.calls == 1
    runner = workflow._runner(cp)
    state, _ = asyncio.run(runner._stored(runner._config(SCOPE_A, run_id)))
    stored = _unpack(state.notes["specialist_results"])
    assert [r["specialist"] for r in stored] == ["docs"] and state.model_calls > 0

    again = _Corpus()
    chat = _chat([tool_calls_reply(CALL_NORTH), DONE])
    resumed = asyncio.run(workflow.resume(SCOPE_A, run_id, **_kw(source, chat, retrievers={"docs": again}, **kw)))
    assert again.calls == 0  # the stored specialist is not re-run
    routes = [json.loads(r.messages[1].content) for r in chat.requests if r.messages[0].content == ROUTE_SYSTEM_V1]
    assert [route["sources"][0]["id"] for route in routes] == ["sales_north"]
    assert resumed.status == "answered" and resumed.multi == reference.multi
    assert resumed.trace["model_calls"] <= config.limits.max_model_calls
    assert len(crashing.requests) + len(chat.requests) <= config.limits.max_model_calls + 1  # +1: the refused call


def _crash_merge(monkeypatch):
    def boom(_results):
        raise RuntimeError("crash in merge")

    real = multi_agent._merge_results
    monkeypatch.setattr(multi_agent, "_merge_results", boom)
    return real


@needs_extra
def test_resume_after_a_crash_in_merge_reuses_stored_results_with_no_model_calls(source, monkeypatch):
    cp = memory_checkpointer()
    run_id = "77777777-7777-4777-8777-777777777777"
    workflow = MultiAgentWorkflow(_config(DOCS, NORTH))
    reference = _run(
        _config(DOCS, NORTH), source, _chat([tool_calls_reply(CALL_DOCS), tool_calls_reply(CALL_NORTH), DONE])
    )
    real = _crash_merge(monkeypatch)
    chat = _chat([tool_calls_reply(CALL_DOCS), tool_calls_reply(CALL_NORTH), DONE])
    ledger = UsageLedger()
    with pytest.raises(WorkflowError):
        asyncio.run(
            workflow.answer(SCOPE_A, QUESTION, run_id=run_id, **_kw(source, chat, ledger=ledger, checkpointer=cp))
        )
    monkeypatch.setattr(multi_agent, "_merge_results", real)

    spy = _chat([])  # any model call would pop from an empty queue or fail the dispatch
    corpus = _Corpus("The north office opened in 2020.")  # a changed source must not matter: nothing is retrieved
    resumed = asyncio.run(
        workflow.resume(
            SCOPE_A, run_id, **_kw(source, spy, ledger=ledger, checkpointer=cp, retrievers={"docs": corpus})
        )
    )
    assert not spy.requests and corpus.calls == 0
    assert resumed.status == "answered" and resumed.multi == reference.multi
    strip = lambda tasks: [t.model_copy(update={"sub_run_id": t.sub_run_id.split(":")[1]}) for t in tasks]  # noqa: E731
    assert strip(resumed.subtasks) == strip(reference.subtasks)
    assert [t.sub_run_id for t in resumed.subtasks] == [f"{run_id}:0", f"{run_id}:1"]
    with pytest.raises(WorkflowError) as other:  # the thread id is built from the scope
        asyncio.run(workflow.resume(SCOPE_B, run_id, **_kw(source, spy, checkpointer=cp)))
    assert other.value.code == "checkpoint_not_found" and not spy.requests


@needs_extra
def test_tampered_checkpoint_scope_is_refused_on_resume(source, monkeypatch):
    cp = memory_checkpointer()
    run_id = "88888888-8888-4888-8888-888888888888"
    workflow = MultiAgentWorkflow(_config(DOCS, NORTH))
    _crash_merge(monkeypatch)
    chat = _chat([tool_calls_reply(CALL_DOCS), DONE])
    with pytest.raises(WorkflowError):
        asyncio.run(workflow.answer(SCOPE_A, QUESTION, run_id=run_id, **_kw(source, chat, checkpointer=cp)))
    runner = workflow._runner(cp)
    config = runner._config(SCOPE_A, run_id)
    stored = asyncio.run(runner._graph.aget_state(config)).values["wf"]
    update = {"wf": {**stored, "tenant_id": SCOPE_B.tenant_id}}
    asyncio.run(runner._graph.aupdate_state(config, update, as_node="run_specialists"))
    spy = _chat([])
    with pytest.raises(WorkflowError) as info:
        asyncio.run(workflow.resume(SCOPE_A, run_id, **_kw(source, spy, checkpointer=cp)))
    assert info.value.code == "scope_mismatch" and not spy.requests


# ---- tool approvals (ADR-0029 D8) -------------------------------------------------------------------------------

WRITER = {"id": "writer", "kind": "tool", "description": "Writes a note", "tool": "lookup", "read_only": False}
CALL_WRITER = ("writer", {"question": "Write the note"})


def test_merge_pending_approval_abstains_even_when_another_specialist_answered():
    pending = {**_result(1, "writer", "abstained"), "reason": "approval_pending", "approvals": ["b-id", "a-id"]}
    expired = {**_result(2, "other", "abstained"), "reason": "approval_expired", "approvals": ["a-id"]}
    results = [
        _result(0, "docs", evidence=[_corpus_item("S1", "Opened in 2019.")], answer="Opened in 2019 [S1]."),
        expired,
        pending,
    ]
    merged = _merge_results(results)
    assert merged["multi"] is None and merged["reason"] == "approval_pending"
    assert merged["approvals"] == ["a-id", "b-id"]  # deduplicated and sorted


@needs_extra
def test_specialist_with_pending_approval_abstains_the_run_and_lists_the_id(source):
    schema = {
        "type": "object",
        "properties": {"query": {"type": "string", "maxLength": 40}},
        "required": ["query"],
        "additionalProperties": False,
    }
    descriptor = ToolDescriptor(
        name="lookup",
        description="Operator tool",
        input_schema=schema,
        input_schema_sha256=schema_sha256(schema),
        read_only=False,
        timeout_s=2,
        max_result_chars=256,
    )
    ran = []

    async def lookup(_scope, _actor, args):
        ran.append(args)
        return "done"

    uow = InMemoryUnitOfWorkFactory()
    run_id = "5b0c8d2e-1f3a-4b6c-9d7e-8a9b0c1d2e3f"
    gate = approving(
        lambda store: FunctionToolSource("writer", SCOPE_A, {"lookup": (descriptor, lookup)}, store, lambda: NOW),
        uow=uow,
        run_id=run_id,
        clock=lambda: NOW,
    )
    chat = _chat([tool_calls_reply(CALL_DOCS), tool_calls_reply(CALL_WRITER), DONE])
    result = _run(_config(DOCS, WRITER), source, chat, tool_sources={"writer": gate}, run_id=run_id)

    async def stored():
        async with uow(read_only=True) as u:
            return await u.approvals.list(SCOPE_A, now=NOW)

    (request,) = asyncio.run(stored())
    assert result.status == "abstained" and result.reason == "approval_pending" and result.multi is None
    assert result.approvals == (request.id,) and not ran
    assert [(t.specialist, t.status, t.reason) for t in result.subtasks] == [
        ("docs", "answered", None),
        ("writer", "abstained", "approval_pending"),
    ]


@needs_extra
def test_specialist_without_the_gate_carries_its_failure_up(source):
    ran = []

    async def lookup(_scope, _actor, args):
        ran.append(args)
        return "no"

    schema = {
        "type": "object",
        "properties": {"query": {"type": "string", "maxLength": 40}},
        "required": ["query"],
        "additionalProperties": False,
    }
    descriptor = ToolDescriptor(
        name="lookup",
        description="Operator tool",
        input_schema=schema,
        input_schema_sha256=schema_sha256(schema),
        read_only=False,
        timeout_s=2,
        max_result_chars=256,
    )
    raw = FunctionToolSource("writer", SCOPE_A, {"lookup": (descriptor, lookup)}, InMemoryApprovalStore(), lambda: NOW)
    cp = memory_checkpointer()
    run_id = "5b0c8d2e-1f3a-4b6c-9d7e-8a9b0c1d2e3f"
    config = _config(DOCS, WRITER)
    chat = _chat([tool_calls_reply(CALL_WRITER), DONE])
    result = _run(config, source, chat, tool_sources={"writer": raw}, run_id=run_id, checkpointer=cp)
    assert result.status == "abstained" and result.reason == "approval_not_configured" and not ran
    runner = MultiAgentWorkflow(config)._runner(cp)
    state, _ = asyncio.run(runner._stored(runner._config(SCOPE_A, run_id)))
    (stored,) = _unpack(state.notes["specialist_results"])
    assert stored["failed"] == [{"source_id": "writer", "code": "approval_not_configured", "approval_id": None}]
