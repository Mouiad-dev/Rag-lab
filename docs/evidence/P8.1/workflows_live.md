# P8.1 live run: R29, R30, R32 on local Ollama

Status: **not run**. No live numbers exist yet. The orchestrator runs the opt-in test; this file must then be replaced with the printed output (command, date, models, per-case results, model calls, wall time). Until then no live figure may be quoted.

## Command (local Ollama only, no keys, no paid calls)

```bash
RAG_LIVE_OLLAMA=1 uv run pytest tests/live/test_workflows_live.py -m live -v -s -p no:cacheprovider
```

Needs the local models `gemma4:e4b` (chat) and `bge-m3` (embeddings), already pulled; no download.

## What the test prints (all structural, no quality assertion)

- R29: `recovery_en`, `recovery_ar` (the first retrieval is replaced by distractor chunks by a wrapper, so the grader must reject it and the rewrite must find the fact) and `unanswerable` (dense retrieval, out-of-corpus question): status, workflow status, decisions, calls by role, model calls, wall time.
- R30: six hand-labelled single-claim cases (4 English, 2 Arabic; 3 gold supported, 3 gold unsupported) with a forced generator reply and the real judge; the `judge_confusion` result (false-positive rate); one two-claim answer that shows drop or abstain.
- R32: the 12 labelled cases of `tests/answering/fixtures/r32_routes.json` end to end: route, rule, status, model calls per case; route accuracy, fallback rate, confusion, model calls per route.

## Results

not run

## Offline reference (deterministic, scripted models, not live)

These come from the offline test suite and do not replace the live run:

- R32 rule router on the 12-case fixture (no model call): 11 of 12 correct, fallback 0 of 12; the one error is `en4` (a single question with "and" goes to `advanced`). Test: `tests/answering/test_routing.py::test_evaluate_router_exact_numbers_and_the_known_clause_error`.
- R29 scripted recovery: 6 model calls (grader 4, rewriter 1, generator 1); scripted no-progress: 3 calls, no generator call. Tests: `tests/answering/test_crag.py`.
- R30 scripted judge false positive: the claim "every 91 hours" against a passage that says 17 minutes is accepted when the scripted judge says "supported"; `judge_lexical_disagree` counts it. Test: `tests/answering/test_self_check.py::test_judge_false_positive_is_accepted_and_shows_as_disagreement`.
