# P8.5 Tech Scout live run

Status: **run once on 2026-12-04** (owner OK "run all" on 2026-12-04). Result: 1 passed in 64.70 s.

## Live run 2026-12-04

Local Ollama 0.40.19, `gemma4:e4b` (`dc35e8d9c606`), code at `d1aff82`, no `GITHUB_TOKEN`, no keys, USD 0. Real arXiv and GitHub fetches.

```bash
RAG_LIVE_SCOUT=1 uv run pytest tests/live/test_scout_live.py -m live -v -s -p no:cacheprovider
# stop_reason=cap_triaged
# counts={'fetched': 13, 'findings': 13, 'triaged': 5, 'proposals': 0, 'duplicates': 0, 'errors': 0,
#         'near_dup_done': 0, 'near_dup_skipped': 1, 'keyword_digest': 0}
# 1 passed in 64.70s
```

What this shows: the dry run fetched 13 items, triaged 5 and stopped on the triage cap (expected with these small limits); every claim URL was among the fetched URLs and `config/techniques.json` did not change. It made **0 proposals**: none of the 5 triaged items became a proposal, so the proposal path is still not exercised live. One near-duplicate check was skipped (`near_dup_skipped: 1`). Token counts and per-item triage outputs are not printed by the test, so they are not recorded here.

## What exists

The opt-in test `tests/live/test_scout_live.py`. Without `RAG_LIVE_SCOUT=1` it is skipped (`1 skipped`). When enabled it does a dry run with:

- real arXiv and GitHub fetches, at most 10 items each, with the configured per-host intervals (arXiv 3 s, GitHub 6 s);
- triage on the local Ollama profile `local-chat` (`gemma4:e4b`, structured output), no keys, USD 0, built the same way as the `scout.run` job (`build_registry` plus a `RunBudget`);
- the in-memory store; no database, no files written.

It asserts structure only: a stop code is set, every claim URL is among the fetched URLs, `max_llm_triaged_items` is respected, `config/techniques.json` is unchanged. It prints the stop code and counts. A cap stop code (for example `cap_fetched` after 20 items, or `cap_triaged`) is expected with these small limits and is not a failure. The paid `anthropic-haiku` profile is not used.

Command:

```bash
RAG_LIVE_SCOUT=1 uv run pytest tests/live/test_scout_live.py -m live -v -s -p no:cacheprovider
```

Needs Ollama running with `gemma4:e4b`. `GITHUB_TOKEN` is optional (higher GitHub search limit).
