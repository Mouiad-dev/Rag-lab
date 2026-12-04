"""Every production schema sent as a structured-output schema must fit the supported subset."""

import asyncio
import json

import pytest
from rag_foundry_answering import agentic, crag, multi_source, multihop, self_check, sql_retrieval, web_answer
from rag_foundry_chunking import llm_boundaries, propositions
from rag_foundry_evaluation.judge import LlmJudge
from rag_foundry_indexing import (
    decompose,
    graph_community,
    graph_extract,
    graph_global,
    hyde,
    kag_extract,
    kag_retrieve,
    llm_rerank,
    multi_query,
    raptor_build,
    representation_build,
    rewrite,
    self_query,
    step_back,
)
from rag_foundry_providers.structured import check_schema_subset

from tests.chunking._scripted_models import ScriptedChat

COMPLIANT = {
    "judge": LlmJudge()._schema(),
    "self_query": self_query.FILTER_SCHEMA,
    "kag_extract": kag_extract._SCHEMA,
    "multihop_bridge": multihop.BRIDGE_SCHEMA,
    "multihop_plan": multihop.PLAN_SCHEMA,
    "agentic": agentic.AGENT_SCHEMA,
    "breaks": llm_boundaries.BREAKS_SCHEMA,
    "propositions": propositions.PROPOSITIONS_SCHEMA,
    "decompose": decompose.DECOMPOSE_SCHEMA,
    "graph_community": graph_community._SCHEMA,
    "graph_extract": graph_extract._SCHEMA,
    "graph_global_map": graph_global._MAP_SCHEMA,
    "graph_global_reduce": graph_global._REDUCE_SCHEMA,
    "multi_query": multi_query.MULTI_QUERY_SCHEMA,
    "raptor_build": raptor_build._SCHEMA,
    "rewrite": rewrite.REWRITE_SCHEMA,
    "step_back": step_back.STEP_BACK_SCHEMA,
    "crag_grade": crag.GRADE_SCHEMA,
    "self_check": self_check.VERDICT_SCHEMA,
    "hyde": hyde.HYDE_SCHEMA,
    "llm_rerank": llm_rerank.RERANK_SCHEMA,
    "multi_representation": representation_build.MultiRepresentationBuilder.schema,
    "contextual_prefix": representation_build.ContextualPrefixBuilder.schema,
    "web_answer": web_answer.WEB_ANSWER_SCHEMA,
}

# Polymorphic plan/route objects cannot be expressed in the subset (open step/filter/args shapes).
# Their call sites send response_schema=None, so they keep working on structured-output profiles.
OPEN = {
    "kag_retrieve_plan": kag_retrieve._PLAN_SCHEMA,
    "sql_plan": sql_retrieval._PLAN_SCHEMA,
    "multi_source_route": multi_source._ROUTE_SCHEMA,
}


@pytest.mark.parametrize("name", sorted(COMPLIANT))
def test_production_schema_fits_subset(name):
    check_schema_subset(COMPLIANT[name])


@pytest.mark.parametrize("name", sorted(OPEN))
def test_open_schemas_are_still_outside_the_subset(name):
    # Documents the known gap; when one is made compliant, send it again and move it to COMPLIANT.
    with pytest.raises(ValueError):
        check_schema_subset(OPEN[name])


def test_self_query_empty_encoding_is_absent():
    empty = {"document_refs": [], "media_types": [], "created_from": "", "created_to": ""}
    null = dict.fromkeys(empty)
    results = []
    for payload in (empty, null):
        chat = ScriptedChat(lambda _request, p=payload: (json.dumps(p), "stop"))
        results.append(asyncio.run(self_query.SelfQuery().parse("q", choices=(), chat=chat)))
    assert [r.status for r in results] == ["no_filter", "no_filter"]
    assert all(r.filter is None for r in results)


def test_agentic_empty_tool_query_is_absent():
    allowed = {"C01"}
    assert agentic._parse_action({"action": "answer", "tool": "", "query": ""}, allowed) == ("answer", None, None)
    assert agentic._parse_action({"action": "abstain"}, allowed) == ("abstain", None, None)
    assert agentic._parse_action({"action": "answer", "tool": "C01", "query": ""}, allowed) is None
    assert agentic._parse_action({"action": "search", "tool": "C01", "query": "x"}, allowed) == ("search", "C01", "x")


def test_kag_extract_shape_empty_strings_are_absent():
    ents, facts = kag_extract.KagGraphBuilder._shape(
        {
            "entities": [],
            "facts": [
                {"subject": "a", "predicate": "p", "object": "", "value": "7", "quote": "q"},
                {"subject": "a", "predicate": "r", "object": "b", "value": "", "quote": "q"},
            ],
        }
    )
    assert facts[0]["object"] is None and facts[0]["value"] == "7"
    assert facts[1]["object"] == "b" and facts[1]["value"] is None
