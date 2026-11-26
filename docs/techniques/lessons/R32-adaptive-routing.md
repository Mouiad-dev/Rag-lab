# R32: adaptive routing (adaptation, L1 rules)

## What it is
A router chooses how much machinery a question gets: answer directly, retrieve then answer, or run the corrective workflow. R32 is a `workflow` plugin (`rag_foundry_answering.routing`) that implements the RT-QUERY router at policy level L1 (rules) from `docs/architecture/ROUTER_DESIGN.md`.

## What we built
- Graph `route -> execute`. The router reads question features only (length, Arabic share, clause count, hard constraints, small talk, has index) and calls no model. Rules in order: forced route, `no_index` goes `direct`, `too_long` falls back to L0 `retrieval` (`fallback_used`), `small_talk` goes `direct` unless a hard constraint is present, `multi_clause` goes `advanced`, otherwise `retrieval`.
- Routes: `direct` is R01 (no retrieval, labelled ungrounded), `retrieval` is the injected retriever (R02 path), `advanced` is a nested R29 run with its own checkpoint and a budget allowance taken from the outer run.
- The decision is recorded without question text (`RouteDecision`: rule, features, reason, fallback, forced, cost). `confidence` is None (rules are not calibrated); `params` and `alternatives` stay empty.
- `evaluate_router` reports route accuracy (a case is correct when the choice is in its `acceptable` set), a confusion matrix, per-cohort accuracy and the fallback rate.

## Fidelity: adaptation
Follows the adaptive-RAG idea (route by question complexity) with hand-written rules instead of a trained classifier. No L2 or L3 routing (learned or LLM routers), no cost-aware policy. The `choice` field uses route names; the trace records catalogue ids.

## Success example
"Compare the observatory and the museum." goes `advanced` by `multi_clause`; "Hi" goes `direct` by `small_talk`; a plain single question goes `retrieval`. On the 12 hand-labelled cases (`tests/answering/fixtures/r32_routes.json`) the rule router gets 11 of 12 correct, fallback 0 of 12, 0 router model calls (offline, deterministic: `tests/answering/test_routing.py`). Live (local `gemma4:e4b`, 2026-11-27): model calls per case were direct 1, retrieval 1, advanced 6-12; the known error `en4` went `advanced`, where R29 used 12 calls and ended `no_progress` while the outer graph state showed `completed`. Answer quality was not judged; see `docs/evidence/P8.1/workflows_live.md`.

## Losing example
`en4`, "What are the opening hours and the address of the library?", is one question with two asks joined by "and". The clause rule counts two clauses and sends it to `advanced` where `retrieval` was enough: a wrong route that costs extra grader calls. It is the one error of the 11/12 above (cohort `en` 3 of 4). The rules also cannot see a conjunction attached to the next word in Arabic (fixture `ar4`; it lands on the acceptable route here, but because the rule did not fire, not because it understood).

## Known behaviours to remember
- When the nested R29 run ends `budget_exhausted` or `no_progress`, the returned `WorkflowAnswer` carries that status, but the outer checkpointed graph state ends `completed` (the runner cannot set an exit from inside a node). The trace keys `graph_exit_status` and `graph_exit_reason` show the graph state. Known limit; follow-up: let `NodeResult` carry an exit status.
- `forced` beats `no_index`: forcing `retrieval` or `advanced` with no index runs with `index_version=None`. A known gap.
- Route-level accuracy is not answer quality; a correct route can still give a bad answer.

## Limits
Twelve cases, hand labelled by one person, written together with the rules (the fixture is not held out); no calibration; no L2/L3 routers; no cost model beyond counted calls; the `acceptable` sets are our judgement.

## What validation would need
A larger held-out labelled set with Arabic, English, mixed and unanswerable cohorts, router errors reported per cohort next to end-to-end quality and cost against always-`retrieval` and always-`advanced` baselines, and a comparison with an L2 or L3 router.
