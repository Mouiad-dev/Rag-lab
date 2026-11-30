"""Opt-in live structured-output run on local Ollama (P8.5-03b). Skipped unless RAG_LIVE_OLLAMA=1.

No keys, no paid calls. Checks invariants only (schema-valid dict or invalid_structured_output with usage);
it says nothing about answer quality.
Run: RAG_LIVE_OLLAMA=1 uv run --no-sync pytest tests/live/test_structured_live.py -m live -v -s -p no:cacheprovider
"""

import asyncio
import os
import time

import pytest
from rag_foundry_core.settings import load_settings
from rag_foundry_evaluation.judge import LlmJudge
from rag_foundry_providers.adapters.ollama import OllamaChatModel, ollama_chat_profile
from rag_foundry_providers.errors import ProviderCallError
from rag_foundry_providers.messages import ChatMessage, ChatRequest
from rag_foundry_providers.structured import check_schema_subset, validate_instance

from tests.evaluation._judge_items import judge_items_v1
from tests.providers.test_structured_output import TRIAGE_SCHEMA

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RAG_LIVE_OLLAMA") != "1", reason="RAG_LIVE_OLLAMA=1 is not set"),
]

_QUESTIONS = (
    (
        "en",
        "Triage this paper: 'Hybrid BM25 + dense retrieval with reciprocal rank fusion', https://arxiv.org/abs/0000.00000",
    ),
    (
        "ar",
        "\u0647\u0644\u0020\u064a\u062f\u0639\u0645\u0020\u0647\u0630\u0627\u0020\u0627\u0644\u0646\u0638"
        "\u0627\u0645\u0020\u0627\u0644\u0628\u062d\u062b\u0020\u0627\u0644\u0647\u062c\u064a\u0646\u061f https://arxiv.org/abs/0000.00000",
    ),
)


def _model():
    profile = ollama_chat_profile()
    caps = profile.capabilities.model_copy(update={"structured_output": True})
    return OllamaChatModel(
        profile.model_copy(update={"capabilities": caps}), api_base=load_settings().ollama_base_url, timeout_s=600.0
    )


def test_structured_triage_live():
    check_schema_subset(TRIAGE_SCHEMA)
    model = _model()

    async def run():
        for lang, text in _QUESTIONS:
            request = ChatRequest(
                messages=(
                    ChatMessage(role="system", content="Reply with one JSON object that matches the schema."),
                    ChatMessage(role="user", content=text),
                ),
                max_output_tokens=800,
                response_schema=TRIAGE_SCHEMA,
            )
            start = time.perf_counter()
            try:
                result = await model.complete(request)
            except ProviderCallError as exc:
                assert exc.reason == "invalid_structured_output" and exc.usage is not None
                print(
                    f"[{lang}] invalid_structured_output in {time.perf_counter() - start:.1f}s "
                    f"tokens_out={exc.usage.output_tokens}"
                )
                continue
            assert isinstance(result.structured, dict) and validate_instance(TRIAGE_SCHEMA, result.structured)
            s = result.structured
            print(
                f"[{lang}] valid in {time.perf_counter() - start:.1f}s maturity={s['maturity']} "
                f"phase={s['suggested_phase']} confidence={s['confidence']} claims={len(s['claims'])} "
                f"tokens_in={result.usage.input_tokens} tokens_out={result.usage.output_tokens}"
            )

    asyncio.run(run())


def test_structured_judge_live():
    model = _model()
    judge = LlmJudge()

    async def run():
        for item in judge_items_v1().items[:3]:
            verdict = await judge.judge(item, chat=model)
            print(f"[judge] {item.item_id}: status={verdict.status} label={verdict.label}")
            assert verdict.status in {"ok", "invalid_output"}

    asyncio.run(run())
