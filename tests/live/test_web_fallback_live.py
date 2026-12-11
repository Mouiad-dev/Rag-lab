import asyncio
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from rag_foundry_answering.web_fallback import WebFallbackConfig, WebFallbackWorkflow
from rag_foundry_answering.web_policy import WebFallbackPolicy
from rag_foundry_providers.adapters.searxng import SearxngWebSearch
from rag_foundry_providers.ledger import UsageLedger

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from test_agentic_live import CANARY, LIMITS, _bounded, _build, _chat, _kwargs, _timed, _wall, _warm  # noqa: E402

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RAG_LIVE_OLLAMA") != "1", reason="RAG_LIVE_OLLAMA=1 is not set"),
    pytest.mark.skipif(os.environ.get("RAG_LIVE_WEB") != "1", reason="RAG_LIVE_WEB=1 is not set"),
    pytest.mark.skipif(not os.environ.get("RAG_SEARXNG_URL"), reason="RAG_SEARXNG_URL is not set"),
]

EN_PUBLIC_Q = "Who wrote the novel Things Fall Apart?"
AR_PUBLIC_Q = (
    "\u0645\u0646 "
    + "\u0643\u062a\u0628 "
    + "\u0631\u0648\u0627\u064a\u0629 "
    + "\u0627\u0644\u0623\u0634\u064a\u0627\u0621 "
    + "\u062a\u062a\u0647\u0627\u0648\u0649\u061f"
)
MAX_SEARCHES_PER_RUN = 1  # web_fallback.py: the single "web" node calls WebGate.search once, then ends the run


class RecordingWeb:
    def __init__(self):
        self._inner = SearxngWebSearch(os.environ.get("RAG_SEARXNG_URL") or None)
        self.provider_id = self._inner.provider_id  # required by the WebSearch port
        self.calls = 0
        self.received = []
        self.hostnames = []

    async def search(self, query, *, max_results):
        self.calls += 1
        self.received.append((query, max_results))
        response = await self._inner.search(query, max_results=max_results)
        for item in response.results:
            host = urlsplit(item.url).hostname
            if host:
                self.hostnames.append(host)
        return response


def test_r44_web_fallback_real_searxng_live():
    async def run():
        policy = WebFallbackPolicy(web_fallback=True, mode="enriched", private_terms=(CANARY,))
        workflow = WebFallbackWorkflow(WebFallbackConfig(policy=policy, limits=LIMITS))
        cases = (
            ("public_en", EN_PUBLIC_Q, True),
            ("public_ar", AR_PUBLIC_Q, True),
            ("canary_in_question", EN_PUBLIC_Q + " " + CANARY, False),
        )
        with tempfile.TemporaryDirectory() as tmp:
            settings, scope, anchors, version, _index, dense, _small, _bm25, embedder, _view = await _build(tmp)
            await _warm(settings, embedder)
            chat = _chat(settings)
            for name, question, strict in cases:
                web = RecordingWeb()
                started = _timed()
                result = await workflow.answer(
                    scope,
                    question,
                    **_kwargs(anchors, version, chat, UsageLedger(), dense),
                    web_search=web,
                )
                wall = _wall(started)
                print(
                    f"R44-web case={name} status={result.status} reason={result.reason} "
                    f"decision={result.trace['web']!r} searches={web.calls} "
                    f"hostnames={sorted(set(web.hostnames))} calls={result.trace['model_calls']} wall_s={wall:.1f}"
                )
                if strict:
                    _bounded(result)
                else:
                    assert result.status in ("answered", "abstained", "ungrounded")
                    assert result.trace["model_calls"] <= LIMITS.max_model_calls
                    assert result.trace["steps"] <= LIMITS.max_steps
                    assert result.workflow_status in ("completed", "budget_exhausted", "no_progress", "cancelled")
                assert web.calls <= MAX_SEARCHES_PER_RUN
                for query, max_results in web.received:
                    assert 1 <= len(query) <= policy.max_chars
                    assert len(query.split()) <= policy.max_terms
                    assert not re.search(r"\d", query)
                    assert CANARY not in query
                    assert 1 <= max_results <= policy.max_results
                if result.status == "answered":
                    assert result.reason == "public_web"

    asyncio.run(run())
