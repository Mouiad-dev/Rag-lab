"""Opt-in live Tech Scout dry run (P8.5-08). Skipped unless RAG_LIVE_SCOUT=1.

Real arXiv and GitHub fetches (10 items each, polite per-host intervals from the config), triage on the local
Ollama profile `local-chat` (no keys, USD 0), in-memory store, dry run. It checks structure and caps only; it
says nothing about triage quality or dedup precision. The paid `anthropic-haiku` profile is not used.
Run: RAG_LIVE_SCOUT=1 uv run pytest tests/live/test_scout_live.py -m live -v -s -p no:cacheprovider
"""

import asyncio
import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_scout.config import load_scout_config
from rag_foundry_scout.memory import InMemoryScoutStore
from rag_foundry_scout.pipeline import run_scout
from rag_foundry_techniques.catalogue import load_catalogue
from rag_foundry_worker.scout_job import _load_model_selection, _make_fetchers

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RAG_LIVE_SCOUT") != "1", reason="RAG_LIVE_SCOUT=1 is not set"),
]

_ROOT = Path(__file__).resolve().parents[2]
_PER_SOURCE_ITEMS = 10
_MAX_TRIAGED = 5


class _CappedFetcher:
    """Lower the per-source item limit so the live run stays small."""

    def __init__(self, inner, cap: int, error_log: list[str] | None = None) -> None:
        self._inner = inner
        self._cap = cap
        self._error_log = error_log

    async def fetch(self, since, limit):
        batch = await self._inner.fetch(since, min(limit, self._cap))
        if self._error_log is not None:
            self._error_log.extend(batch.error_codes)  # the report keeps only the count, so record the codes here
        return batch


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_scout_dry_run_live():
    catalogue_path = _ROOT / "config" / "techniques.json"
    before = _digest(catalogue_path)
    base = load_scout_config(_ROOT / "config" / "scout.example.json")
    assert base.model_profile == "local-chat"
    config = base.model_copy(
        update={
            "budget": base.budget.model_copy(
                update={"max_fetched_items": 2 * _PER_SOURCE_ITEMS, "max_llm_triaged_items": _MAX_TRIAGED}
            )
        }
    )
    chat, budget, _ledger, _profile = _load_model_selection(_ROOT / "config" / "providers.example.json", config)
    assert chat is not None and budget is not None
    error_log: list[str] = []
    raw_fetchers = _make_fetchers(config, lambda: datetime.now(UTC))
    fetchers = [_CappedFetcher(f, _PER_SOURCE_ITEMS, error_log) for f in raw_fetchers]
    store = InMemoryScoutStore()

    async def run():
        return await run_scout(
            LOCAL_DEV_SCOPE,
            config,
            fetchers,
            store,
            load_catalogue(catalogue_path),
            lambda: datetime.now(UTC),
            chat=chat,
            budget=budget,
            dry_run=True,
        )

    report = asyncio.run(run())
    print(f"stop_reason={report.stop_reason} counts={dict(report.counts)}")
    print(f"fetch_error_codes={error_log}")
    assert report.stop_reason
    assert report.dry_run is True
    fetched_urls = {finding.candidate.source.url for finding in report.findings}
    for proposal in report.proposals:
        for claim in proposal.claims:
            assert claim.source_url in fetched_urls
    assert report.counts.get("triaged", 0) <= _MAX_TRIAGED
    assert _digest(catalogue_path) == before
