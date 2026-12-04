# R36: multi-agent retrieval (adaptation)

## Method and implementation

A supervisor model splits one question into at most `max_subtasks` bounded subtasks and delegates each to a specialist by calling that specialist's tool. The supervisor graph comes from the optional `langgraph-supervisor` package (version 0.0.31; owner decision D6 in [ADR-0026](../../decisions/ADR-0026-tools-and-data.md)). Its model is a thin adapter over our chat port, so every supervisor call counts against `limits.max_model_calls`. Specialists run in-process, one after another.

## Fidelity

Adaptation of the orchestrator-workers pattern; not a published method. Exact differences:

- built on `langgraph-supervisor` 0.0.31, whose authors now recommend the manual tool-handoff pattern instead of the library; the owner chose it anyway. Only `create_supervisor(agents=[], tools=[...])` is used, so a hand-written loop would touch one module;
- each specialist is a single-source R35 run (which reuses the R43 planner and the read-only tool guard) with its own call sub-budget; specialists run sequentially, not in parallel;
- a specialist tool takes only `question`; scope comes from the run by closure and `actor` from the caller. More handoffs than `max_subtasks`, an unknown tool or any extra argument ends the run `plan_invalid` before a specialist runs;
- the merge makes no model call: it renumbers markers and applies the R35 citation and number checks to the specialists' own cited answers;
- number conflicts are matched by SQL column name only, so unrelated columns with the same name (such as `count`) from two SQL specialists end as `conflicting_evidence` (conservative, can false-abstain);
- persistence is per supervisor turn: a finished specialist is saved in the parent state and is not re-run on resume; the supervisor graph itself is never resumed mid-way, and a crash inside one specialist loses only that specialist;
- a budget stop inside a specialist drops its partial result instead of recording it;
- it needs a chat model that declares `tool_calling`; without the extra the workflow fails explicitly (`tool_unavailable`).

## Offline cases and evidence

Success (`tests/answering/test_multi_agent.py`, scripted tool-calling chat): a two-part question runs 2 subtasks (docs, then `sales_north`), both answered and cited `[S1]` and `[Q1]`, with 2 handoffs, 2 supervisor calls, 0 merge calls, and total model calls within the run limit.

Losing cases (offline): two SQL specialists with different numbers abstain `conflicting_evidence` and the disagreement is recorded; a specialist that exhausts its sub-budget (2 calls) is reported `budget_exhausted` while the other answers, with the warning `specialist_abstained`; four handoffs, an unknown tool, or a call adding `tenant_id`, `scope` or `actor` all end `plan_invalid` with 0 corpus calls; supervisor calls count against the run budget.

Cost versus a single agent: no measured number exists. `compare_single_vs_multi` is tested only with scripted values (3 cases; single 9 calls, multi 22 calls); those are fixture numbers that check the arithmetic, not a result. Structurally, multi adds supervisor calls (at least one per handoff plus one to finish) on top of each specialist's own R35 calls. Whether multi-agent answers better is unknown; no live comparison has run, so we cannot say it won or lost.

Live evidence: **pending**. Owner deferred live runs until Phase 8 is done (2026-11-28); see [evidence](../../evidence/P8.3/tools_live.md). In addition the local Ollama chat adapter does not implement `tool_calling`, so R36 has no local live path yet; the live test skips with that reason.

## Limits

Sequential specialists only; no parallel fan-out. Name-only conflict matching. A LangGraph deprecation warning comes from the package's internal `create_react_agent`. No API or UI wiring. Disagreements are recorded, never resolved.

## What validation needs

A tool-calling chat model, then the same labelled questions through R35 single and R36, with per-case calls, tokens, wall time, fan-out, disagreements and answer quality reported separately; a human check that recorded conflicts are real; a decision on keeping the package or moving to the manual pattern.

Live (P8.6, 2026-12-04): a local Ollama tool-calling path exists (`gemma4:e4b`) and R36 ran live on 3 questions: multi answered 3 of 3, single (R35) 2 of 3, 21 vs 12 model calls, 1 disagreement; one run, answers not graded ([evidence](../../evidence/P8.3/tools_live.md)).
