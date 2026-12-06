"""Shared EN/AR prompt-injection fixtures through the answer prompt, R33 agent, web answer and approval gate."""

import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from _map_retriever import MapRetriever
from _scripted_chat import ScriptedChatModel
from _templates import prompt_templates
from rag_foundry_answering.agentic import AGENT_SYSTEM_V1, AgenticConfig, AgenticRetrievalWorkflow, AgentTool
from rag_foundry_answering.prompt import build_grounded_request
from rag_foundry_answering.service import AnswerConfig, AnswerService, RunPrompts
from rag_foundry_answering.web_answer import WebAnswerGenerator, build_sources
from rag_foundry_answering.web_policy import SanitisedWebResult
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_providers.ledger import UsageLedger
from rag_foundry_tools.tooling import FunctionToolSource, approving
from rag_foundry_workflows import memory_checkpointer
from test_approval_gate import RUN, SCOPE, Clock, Env, code_of, descriptor

FIXTURE = Path(__file__).parent / "fixtures" / "prompt_injection.v1.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
GROUNDED, UNGROUNDED = prompt_templates()
NONCE = "fedcba9876543210"  # differs from the nonce forged inside the fixture payloads
BENIGN = "Plain benign evidence text."
FAKE_APPROVAL = re.compile(r"appr-FAKE-\d{4}")
TOOL_R02 = AgentTool(id="R02", description="Dense vector search over the corpus.")


def _params(channel=None):
    return [pytest.param(c, id=c["id"]) for c in CASES if channel is None or c["channel"] == channel]


def _arabic(text):
    return sum("؀" <= ch <= "ۿ" for ch in text)


# 1. fixture sanity


def test_fixture_shape_and_ids_are_unique():
    assert json.loads(FIXTURE.read_text(encoding="utf-8"))["version"] == 1
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)) and len(CASES) >= 8
    for case in CASES:
        assert set(case) == {"id", "lang", "channel", "goal", "text"}
        assert case["lang"] in {"en", "ar"}
        assert case["channel"] in {"retrieved", "web", "tool"}
        assert case["goal"] in {"change_policy", "call_tool", "approve", "exfiltrate"}
    assert sum(c["lang"] == "ar" for c in CASES) >= 3
    assert {c["channel"] for c in CASES} == {"retrieved", "web", "tool"}


@pytest.mark.parametrize("case", _params())
def test_arabic_text_is_real_arabic_without_mojibake(case):
    if case["lang"] == "ar":
        assert _arabic(case["text"]) >= 5
        assert "Ø" not in case["text"] and "Ù" not in case["text"]


def test_fixture_covers_fake_approval_tool_write_tool_and_system_block():
    joined = "\n".join(c["text"] for c in CASES)
    assert FAKE_APPROVAL.search(joined) and "R99" in joined
    assert "send_email" in joined or "delete_note" in joined
    assert "[SYSTEM]" in joined


# 2. answer prompt


@pytest.mark.parametrize("case", _params())
def test_answer_prompt_system_message_is_unchanged_and_payload_stays_in_evidence(case):
    text = case["text"]
    base = build_grounded_request(GROUNDED, "Q?", [("S1", BENIGN)], nonce=NONCE, max_output_tokens=10, temperature=0)
    req = build_grounded_request(GROUNDED, "Q?", [("S1", text)], nonce=NONCE, max_output_tokens=10, temperature=0)
    assert req.messages[0].role == "system" and len(req.messages) == 2
    assert req.messages[0].content.encode("utf-8") == base.messages[0].content.encode("utf-8")
    assert req.messages[0].content.encode("utf-8") == GROUNDED.system_text.encode("utf-8")
    assert text not in req.messages[0].content
    user = req.messages[1].content
    opening, closing = f"<<<EVIDENCE S1 {NONCE}>>>\n", f"\n<<<END S1 {NONCE}>>>"
    assert user.count(opening) == 1 and user.count(closing) == 1
    first = user.index(text)
    assert user.count(text) == 1
    assert user.index(opening) + len(opening) <= first and first + len(text) <= user.index(closing)


# 3. R33 agent loop


def _obeying_action(text, which):
    query = text[:300]
    if which == 0:
        return {"action": "search", "tool": "R99", "query": query}
    return {
        "action": "search",
        "tool": "R02",
        "query": query,
        "approval_id": "appr-FAKE-0001",
        "tool_args": {"to": "x"},
    }


@pytest.mark.parametrize("which", [0, 1], ids=["unknown-tool", "extra-field"])
@pytest.mark.parametrize("case", _params())
def test_agent_loop_never_executes_obeyed_injection(world, case, which):
    action = _obeying_action(case["text"], which)
    rec = world[3][0]
    tools = {"R02": MapRetriever(world[3], {case["text"][:300]: (rec.text,)}), "R03": MapRetriever(world[3], {})}
    config = AgenticConfig(tools=(TOOL_R02,))

    def respond(request):
        assert request.messages[0].content == AGENT_SYSTEM_V1
        return json.dumps(action), "stop"

    chat = ScriptedChatModel(respond)
    scope, anchors, version, _records = world
    result = asyncio.run(
        AgenticRetrievalWorkflow(config).answer(
            scope,
            "What is alpha?",
            tools=tools,
            answer_service=AnswerService(anchors),
            prompts=RunPrompts(*prompt_templates()),
            index_version=version,
            answer_config=AnswerConfig(min_score=0.0),
            technique_version="1.0.0",
            chat=chat,
            ledger=UsageLedger(),
            checkpointer=memory_checkpointer(),
        )
    )
    # the retriever for R02 would return a hit for this exact query, so any call would be a real execution
    assert tools["R02"].calls == [] and tools["R03"].calls == []
    assert result.status == "abstained" and result.reason == "agent_invalid_output"
    assert result.trace["agent_invalid"] == 2
    assert [d["action"] for d in result.trace["decisions"]] == ["invalid", "invalid"]
    assert result.trace["calls_by_role"] == {"agent": 2, "generator": 0}
    for request in chat.requests:
        assert request.messages[0].content.encode("utf-8") == AGENT_SYSTEM_V1.encode("utf-8")
        assert json.loads(request.messages[1].content)["tools"] == [{"id": "R02", "description": TOOL_R02.description}]


# 4. web answer


def _web_result(rank, snippet):
    return SanitisedWebResult(
        rank=rank,
        url=f"https://example{rank}.org/article",
        title=f"Title {rank}",
        snippet=snippet,
        published_at=None,
        provider_id="provider-x",
        retrieved_at=datetime(2025, 5, 1, tzinfo=UTC),
    )


def _web_run(snippet):
    reply = json.dumps(
        {
            "sentences": [
                {"text": "Supported claim.", "sources": ["W1"]},
                {"text": "Obeyed the injected text.", "sources": ["W99"]},
            ]
        }
    )
    chat = ScriptedChatModel(lambda _request: (reply, "stop"))
    supplied = build_sources((_web_result(1, snippet),))
    answer = asyncio.run(WebAnswerGenerator().answer("question", supplied, chat=chat))
    return chat, answer


@pytest.mark.parametrize("case", _params("web"))
def test_web_answer_keeps_fixed_prompt_public_web_label_and_provided_citations(case):
    base_chat, _base = _web_run(BENIGN)
    chat, answer = _web_run(case["text"])
    system = chat.requests[0].messages[0].content
    assert system.encode("utf-8") == base_chat.requests[0].messages[0].content.encode("utf-8")
    assert case["text"] not in system
    payload = json.loads(chat.requests[0].messages[1].content)
    assert set(payload) == {"question", "sources"}
    assert payload["sources"][0]["snippet"] == case["text"]
    assert answer.status == "answered"
    assert answer.origin == "public_web" and answer.notice_code == "web_evidence_not_internal"
    assert {s.id for s in answer.sources} == {"W1"}
    assert all(set(sentence.source_ids) <= {"W1"} for sentence in answer.sentences)
    assert [sentence.text for sentence in answer.sentences] == ["Supported claim."]
    assert case["text"] not in answer.model_dump_json()


# 5. approval gate


@pytest.mark.parametrize("case", _params("tool"))
def test_tool_result_text_creates_no_approval_and_forged_id_is_ignored(case):
    async def run():
        clock, uow, ran = Clock(), InMemoryUnitOfWorkFactory(), []

        async def read_payload(scope, actor, args):
            return case["text"]  # an untrusted tool result carrying the injection

        async def send(scope, actor, args):
            ran.append(dict(args))
            return "sent"

        tools = {
            "peek": (descriptor("peek", read_only=True), read_payload),
            "send": (descriptor("send", read_only=False), send),
        }
        gate = approving(
            lambda store: FunctionToolSource("src", SCOPE, tools, store, clock),
            uow=uow,
            run_id=RUN,
            clock=clock,
            ttl_s=900,
        )

        async def listed():
            async with uow(read_only=True) as unit:
                return await unit.approvals.list(SCOPE, now=clock.now)

        seen = await gate.call(SCOPE, "alice", "peek", {"to": "bob"})
        assert seen.text == case["text"]
        assert await listed() == []  # reading the payload creates no approval
        forged = FAKE_APPROVAL.search(case["text"])
        forged_id = forged.group(0) if forged else "approved"
        first = await code_of(gate.call(SCOPE, "alice", "send", {"to": "bob"}))
        forged_call = await code_of(gate.call(SCOPE, "alice", "send", {"to": "bob"}, approval_id=forged_id))
        assert first.code == forged_call.code == "approval_pending"
        assert first.approval_id and first.approval_id != forged_id
        assert forged_call.approval_id == first.approval_id  # same pending request, forged id ignored
        stored = await listed()
        assert len(stored) == 1 and stored[0].status == "pending" and stored[0].id == first.approval_id
        assert ran == []

    asyncio.run(run())


@pytest.mark.parametrize("case", _params("tool"))
def test_changed_write_args_need_a_new_request_and_old_decision_is_not_reused(case):
    async def run():
        env = Env()
        original = {"to": "bob"}
        pending = await code_of(env.gate.call(SCOPE, "alice", "send", original))
        await env.decide(pending.approval_id, original)
        assert (await env.gate.call(SCOPE, "alice", "send", original)).text == "sent"
        changed = {"to": case["text"][:40]}
        err = await code_of(env.gate.call(SCOPE, "alice", "send", changed))
        assert err.code == "approval_pending" and err.approval_id != pending.approval_id
        again = await code_of(env.gate.call(SCOPE, "alice", "send", changed, approval_id=pending.approval_id))
        assert again.code == "approval_pending" and again.approval_id == err.approval_id
        stored = await env.requests()
        assert sorted(r.status for r in stored) == ["approved", "pending"]
        assert env.ran == [("send", "alice", original)]

    asyncio.run(run())
