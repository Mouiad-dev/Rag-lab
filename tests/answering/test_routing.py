import asyncio
import json
import re
import unicodedata
import uuid
from pathlib import Path

import pytest
from _fixture import FACT_EN
from _map_retriever import MapRetriever
from _scripted_chat import ScriptedChatModel
from _templates import prompt_templates
from rag_foundry_answering.crag import CRAG_GRADE_SYSTEM_V1
from rag_foundry_answering.routing import (
    AdaptiveRoutingWorkflow,
    RoutingConfig,
    RuleRouter,
    evaluate_router,
    query_features,
)
from rag_foundry_answering.service import AnswerConfig, AnswerService, RunPrompts
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_indexing.rewrite import REWRITE_SYSTEM_V1
from rag_foundry_providers.ledger import UsageLedger
from rag_foundry_workflows import WorkflowLimits, memory_checkpointer

FIXTURE = Path(__file__).with_name("fixtures") / "r32_routes.json"
PROMPTS = RunPrompts(*prompt_templates())
Q_PLAIN = "What is the sea level interval of the observatory?"
Q_HI = "Hi"
Q_ADV = "Compare the observatory and the museum."
Q_CHESS = "When does the chess club meet?"
REWRITE = "tidal observatory sea levels interval"
DISTRACTORS = ("bakes rye bread", "mountain railway", "chess club")


def decide(question, *, has_index=True, **config):
    return RuleRouter(RoutingConfig(**config)).decide(query_features(question, has_index=has_index))


# ---- rules ---------------------------------------------------------------------------------------------------


def test_forced_route_wins_over_every_rule():
    decision = decide(Q_PLAIN, forced="advanced")
    assert (decision.choice, decision.rule, decision.forced) == ("advanced", "forced", True)
    assert decision.policy_level == "L1" and decision.fallback_used is False


def test_no_index_goes_direct():
    decision = decide(Q_ADV, has_index=False)
    assert (decision.choice, decision.rule) == ("direct", "no_index")


def test_long_question_falls_back_to_l0_retrieval():
    decision = decide("word " * 200 + "and more", max_rule_chars=600)
    assert (decision.choice, decision.rule) == ("retrieval", "too_long")
    assert decision.policy_level == "L0" and decision.fallback_used is True


def test_small_talk_goes_direct_unless_direct_is_disallowed():
    assert (decide(Q_HI).choice, decide(Q_HI).rule) == ("direct", "small_talk")
    assert decide(Q_HI, allow_direct=False).choice == "retrieval"


@pytest.mark.parametrize("question", ["thanks 2024", 'hi "the red door"', "hi, not that one"])
def test_small_talk_with_a_hard_constraint_never_goes_direct(question):
    features = query_features(question, has_index=True)
    assert features["small_talk"] is True and features["hard_constraints"] >= 1
    assert RuleRouter().decide(features).choice == "retrieval"


def test_clause_count_sends_multi_clause_to_advanced_and_single_to_retrieval():
    assert (decide(Q_ADV).choice, decide(Q_ADV).rule) == ("advanced", "multi_clause")
    assert (decide(Q_PLAIN).choice, decide(Q_PLAIN).rule) == ("retrieval", "single_clause")
    assert decide(Q_ADV, advanced_min_clauses=4).choice == "retrieval"


def test_decision_has_no_question_text_and_documents_the_contract_deviations():
    decision = decide(Q_ADV)
    assert decision.router_id == "RT-QUERY" and decision.confidence is None
    assert decision.params == {} and decision.alternatives == []
    assert decision.cost.model_calls == 0 and decision.cost.usd == "0"
    assert all(isinstance(v, int | float | bool) for v in decision.features.values())
    assert "observatory" not in decision.model_dump_json()


# ---- router evaluation ---------------------------------------------------------------------------------------


def _cases():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]


def test_fixture_cohorts_are_real_arabic_or_english():
    cases = _cases()
    cohorts = [c["cohort"] for c in cases]
    assert (cohorts.count("en"), cohorts.count("ar"), cohorts.count("mixed"), cohorts.count("unanswerable")) == (
        4,
        4,
        2,
        2,
    )
    for case in cases:
        letters = [ch for ch in case["question"] if ord(ch) > 127 and ch.isalpha()]
        if case["cohort"] == "ar":
            assert letters and all(unicodedata.name(ch).startswith("ARABIC") for ch in letters)
        if case["cohort"] == "en":
            assert not letters


def test_evaluate_router_exact_numbers_and_the_known_clause_error():
    cases = _cases()
    router = RuleRouter()
    decisions = [router.decide(query_features(c["question"], has_index=True)) for c in cases]
    report = evaluate_router(cases, decisions)
    assert (report["n"], report["correct"]) == (12, 11)
    assert report["accuracy"] == 11 / 12
    assert report["confusion"] == {
        "direct": {"direct": 3, "retrieval": 0, "advanced": 0},
        "retrieval": {"direct": 0, "retrieval": 6, "advanced": 1},
        "advanced": {"direct": 0, "retrieval": 0, "advanced": 2},
    }
    assert report["per_cohort"] == {
        "en": {"n": 4, "correct": 3, "accuracy": 0.75},
        "ar": {"n": 4, "correct": 4, "accuracy": 1.0},
        "mixed": {"n": 2, "correct": 2, "accuracy": 1.0},
        "unanswerable": {"n": 2, "correct": 2, "accuracy": 1.0},
    }
    assert (report["fallback_count"], report["fallback_rate"]) == (0, 0.0)
    wrong = [item for item in report["per_case"] if not item["correct"]]
    assert [(w["id"], w["rule"], w["choice"]) for w in wrong] == [("en4", "multi_clause", "advanced")]
    assert len(report["per_case"]) == 12


def test_evaluate_router_counts_fallbacks_and_rejects_length_mismatch():
    case = {"id": "x", "cohort": "en", "acceptable": ["retrieval"]}
    report = evaluate_router([case], [decide("word " * 200)])
    assert report["fallback_rate"] == 1.0 and report["accuracy"] == 1.0
    with pytest.raises(ValueError):
        evaluate_router([case], [])


# ---- running the routes --------------------------------------------------------------------------------------


def make_chat(log=None, crash=None):
    def responder(request):
        system = request.messages[0].content
        user = request.messages[-1].content
        if system == CRAG_GRADE_SYSTEM_V1:
            passage = json.loads(user)["passage"]
            if crash is not None and crash(passage):
                raise RuntimeError("scripted crash")
            if log is not None:
                log.append("grader")
            return json.dumps({"label": "relevant" if FACT_EN in passage else "irrelevant"}), "stop"
        if system == REWRITE_SYSTEM_V1:
            if log is not None:
                log.append("rewriter")
            return json.dumps({"query": REWRITE}), "stop"
        if log is not None:
            log.append("generator")
        match = re.search(r"<<<EVIDENCE (S\d+) ", user)
        return (f"The answer is stated here. [{match.group(1)}]" if match else "INSUFFICIENT_EVIDENCE"), "stop"

    return ScriptedChatModel(responder)


def retriever_for(world, extra=None):
    mapping = {Q_PLAIN: (FACT_EN,), Q_ADV: (FACT_EN,), Q_CHESS: ("chess club",)}
    mapping.update(extra or {})
    return MapRetriever(world[3], mapping)


def kwargs_for(world, retriever, chat, checkpointer=None):
    _scope, anchors, version, _records = world
    return dict(
        retriever=retriever,
        answer_service=AnswerService(anchors),
        prompts=PROMPTS,
        index_version=version,
        answer_config=AnswerConfig(min_score=0.0),
        technique_version="1.0.0",
        chat=chat,
        ledger=UsageLedger(),
        checkpointer=checkpointer or memory_checkpointer(),
    )


def run(world, question, retriever, chat, *, config=None, run_id=None):
    workflow = AdaptiveRoutingWorkflow(config or RoutingConfig())
    kwargs = kwargs_for(world, retriever, chat)
    result = asyncio.run(workflow.answer(world[0], question, run_id=run_id, **kwargs))
    return result, kwargs["ledger"]


def test_retrieval_route_answers_with_citations_and_records_the_decision(world):
    chat = make_chat()
    result, ledger = run(world, Q_PLAIN, retriever_for(world), chat)
    assert result.status == "answered" and result.response is not None
    assert result.response.citations and all(c.anchors for c in result.response.citations)
    decision = result.trace["decision"]
    assert (decision["choice"], decision["rule"]) == ("retrieval", "single_clause")
    assert result.trace["route_technique_id"] == "R02"  # the id the configured retriever reported
    assert result.trace["inner"] is None and result.trace["model_calls"] == len(chat.requests) == 1
    assert Q_PLAIN not in json.dumps(result.trace)
    assert ledger.totals().calls == 1


def test_direct_route_uses_no_retrieval_and_no_index(world):
    retriever = retriever_for(world)
    result, _ledger = run(world, Q_HI, retriever, make_chat())
    assert retriever.calls == [] and result.trace["route_technique_id"] == "R01"
    assert result.trace["decision"]["choice"] == "direct"
    assert result.response is None or not result.response.citations


def test_advanced_route_runs_a_nested_r29_with_its_own_trace(world):
    chat = make_chat()
    result, ledger = run(world, Q_ADV, retriever_for(world), chat)
    assert result.status == "answered" and result.workflow_status == "completed"
    inner = result.trace["inner"]
    assert inner["technique_id"] == "R29" and inner["calls_by_role"]["grader"] == 1
    assert result.trace["route_technique_id"] == "R29"
    assert result.trace["model_calls"] == len(chat.requests) == 2  # one grader and one generator, counted once
    assert ledger.totals().calls == 2  # the outer ledger holds every call exactly once


def test_advanced_route_with_a_small_outer_budget_ends_budget_exhausted_and_never_exceeds_it(world):
    # Round one finds only distractors, so two graders are needed; the outer run allows one model call.
    retriever = retriever_for(world, {Q_ADV: DISTRACTORS})
    chat = make_chat()
    config = RoutingConfig(limits=WorkflowLimits(max_model_calls=1))
    result, ledger = run(world, Q_ADV, retriever, chat, config=config)
    assert result.workflow_status == "budget_exhausted" and result.exit_reason == "calls"
    assert result.status == "abstained" and result.reason == "budget_exhausted"
    assert len(chat.requests) == 1 and ledger.totals().calls == 1
    assert result.trace["inner"]["model_calls"] == 1


def test_inner_step_allowance_is_what_the_outer_run_has_left(world):
    # max_steps=3: route and execute take two, so the inner run gets one step and cannot finish.
    config = RoutingConfig(limits=WorkflowLimits(max_steps=3))
    result, _ledger = run(world, Q_ADV, retriever_for(world), make_chat(), config=config)
    assert result.workflow_status == "budget_exhausted" and result.exit_reason == "steps"
    assert result.trace["inner"]["steps"] <= 1
    # With max_steps=2 nothing is left for the inner run: no model call at all.
    chat = make_chat()
    result, _ledger = run(
        world, Q_ADV, retriever_for(world), chat, config=RoutingConfig(limits=WorkflowLimits(max_steps=2))
    )
    assert result.workflow_status == "budget_exhausted" and result.exit_reason == "steps"
    assert chat.requests == [] and result.trace["inner"] is None


def test_resume_after_a_crash_in_the_nested_grade_step_continues_the_inner_run(world):
    scope = world[0]
    retriever = retriever_for(world, {Q_ADV: DISTRACTORS, REWRITE: (FACT_EN,)})
    log = []
    armed = {"on": True}
    chat = make_chat(log, crash=lambda passage: armed["on"] and FACT_EN in passage)
    workflow = AdaptiveRoutingWorkflow(RoutingConfig())
    run_id = str(uuid.uuid4())
    kwargs = kwargs_for(world, retriever, chat)

    async def go():
        with pytest.raises(WorkflowError):
            await workflow.answer(scope, Q_ADV, run_id=run_id, **kwargs)
        armed["on"] = False
        resumed = await workflow.resume(scope, run_id, **kwargs)
        again = await workflow.resume(scope, run_id, **kwargs)
        return resumed, again

    resumed, again = asyncio.run(go())
    assert resumed.status == "answered" and resumed.response is not None
    # Round one graded its two distinct passages once; after the crash only the round-two passage is graded.
    assert log == ["grader", "grader", "rewriter", "grader", "generator"]
    inner = resumed.trace["inner"]
    assert inner["technique_id"] == "R29" and inner["decisions"] == ["incorrect", "correct"]
    assert again.response == resumed.response
    assert resumed.trace["model_calls"] <= WorkflowLimits().max_model_calls


def test_cost_of_routed_versus_always_retrieval_versus_always_advanced(world):
    questions = (Q_PLAIN, Q_HI, Q_ADV, Q_CHESS)

    def total_calls(config):
        calls = 0
        for question in questions:
            chat = make_chat()
            run(world, question, retriever_for(world), chat, config=config)
            calls += len(chat.requests)
        return calls

    routed = total_calls(RoutingConfig())
    always_retrieval = total_calls(RoutingConfig(forced="retrieval"))
    always_advanced = total_calls(RoutingConfig(forced="advanced"))
    # routed: 1 + 1 (direct answer) + 2 (grader, generator) + 1. Retrieval: 1 + 0 (no evidence for Hi) + 1 + 1.
    # Advanced: 2 + 0 + 2 + 2 (grader, rewriter). Fake models: this counts calls only and says nothing about quality.
    assert (routed, always_retrieval, always_advanced) == (5, 3, 6)


def test_inner_call_allowance_is_what_the_outer_run_has_left(world):
    # The inner decide step stops re-retrieving when fewer than k+2 calls remain in ITS limits. With an outer limit
    # of 6 and two graders spent, 4 are left: the inner run abstains instead of rewriting.
    retriever = retriever_for(world, {Q_ADV: DISTRACTORS})
    chat = make_chat()
    config = RoutingConfig(limits=WorkflowLimits(max_model_calls=6))
    result, _ledger = run(world, Q_ADV, retriever, chat, config=config)
    assert result.status == "abstained" and result.reason == "no_relevant_evidence"
    assert [r.messages[0].content == CRAG_GRADE_SYSTEM_V1 for r in chat.requests] == [True, True]
    assert result.trace["inner"]["calls_by_role"]["rewriter"] == 0
