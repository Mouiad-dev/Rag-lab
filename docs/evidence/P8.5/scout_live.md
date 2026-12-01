# P8.5 Tech Scout live run

Status: **not run** (owner deferred live runs until Phase 8 is done). There are no live numbers: no real arXiv or GitHub fetch, no model call, no tokens, no wall time and no stop code have been recorded.

## What exists

The opt-in test `tests/live/test_scout_live.py` is written and was only collected. Without `RAG_LIVE_SCOUT=1` it is skipped (`1 skipped`). When enabled it does a dry run with:

- real arXiv and GitHub fetches, at most 10 items each, with the configured per-host intervals (arXiv 3 s, GitHub 6 s);
- triage on the local Ollama profile `local-chat` (`gemma4:e4b`, structured output), no keys, USD 0, built the same way as the `scout.run` job (`build_registry` plus a `RunBudget`);
- the in-memory store; no database, no files written.

It asserts structure only: a stop code is set, every claim URL is among the fetched URLs, `max_llm_triaged_items` is respected, `config/techniques.json` is unchanged. It prints the stop code and counts. A cap stop code (for example `cap_fetched` after 20 items, or `cap_triaged`) is expected with these small limits and is not a failure. The paid `anthropic-haiku` profile is not used.

Command for the owner, when live runs are allowed:

```bash
RAG_LIVE_SCOUT=1 uv run pytest tests/live/test_scout_live.py -m live -v -s -p no:cacheprovider
```

Needs Ollama running with `gemma4:e4b`. `GITHUB_TOKEN` is optional (higher GitHub search limit).
