import asyncio
import os
from urllib.parse import urlsplit

import pytest
from rag_foundry_answering.web_policy import WebFallbackPolicy, WebGate
from rag_foundry_providers.adapters.searxng import SearxngWebSearch

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RAG_LIVE_WEB") != "1", reason="RAG_LIVE_WEB=1 is not set"),
]


def test_r44_enriched_web_search_live():
    async def run():
        question = "What is the official website of the United Nations?"
        gate = WebGate(
            SearxngWebSearch(os.environ.get("RAG_SEARXNG_URL") or None),
            WebFallbackPolicy(web_fallback=True, mode="enriched"),
        )
        decision, results = await gate.search(question)
        hostnames = sorted({urlsplit(item.url).hostname for item in results if urlsplit(item.url).hostname})
        print(decision.model_dump_json())
        print(f"source_hostnames={hostnames}")
        assert decision.reason == "sent"

    asyncio.run(run())
