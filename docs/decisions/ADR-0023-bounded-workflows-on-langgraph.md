# ADR-0023: Bounded workflows on LangGraph

Date: 2026-11-26
Status: Accepted (owner, 2026-11-26)

## Context
P8.1 adds workflow techniques (R29 corrective loop, R30 prompt self-checks, R32 adaptive routing). They need loops, resume and hard limits. LangGraph is the default workflow runtime (owner, 2026-11-26).

## Decision
- Runtime: LangGraph 1.2.24 with langgraph-checkpoint 4.3.2 and langgraph-checkpoint-sqlite 3.1.3 (exact pins, MIT). Our package `rag_foundry_workflows` stays small: secret-free state, limits, pure guards, scoped thread ids, and a runner (P8.1-02).
- Budgets: steps, rounds, wall time, model calls, and USD through `RunBudget`. Tokens are bounded indirectly by `max_model_calls x max_output_tokens` plus input size. Guards run before and after every node.
- No-progress exits: a repeated query hash or a progress check with no new evidence hash ends the run with status `no_progress`. A safe exit never loops.
- Retry ownership (no multiplication across layers): network retries only in provider adapters; domain correction loops only in graphs, capped by `max_rounds`; job retries only in the job engine (P8.4).
- Checkpoint content: IDs, hashes, counters and small JSON notes only. Plain JSON, no pickle (`pickle_fallback=False`). Keys that look like secrets (key, token, secret, password, auth, cookie, bearer, ...) are rejected at every nesting level. Clients, model profiles, URLs and environment values never enter state.
- Thread ids are built from scope: `tenant_id:project_id:run_id`, canonical lowercase UUIDs only.
- Resume re-checks scope and the workflow id and version. Another tenant's run gives the same error as a missing one.
- LangGraph checkpoint tables are managed by LangGraph, not Alembic. A Postgres checkpointer comes with P8.4; SQLite and in-memory are for local use and tests.
- Tracing goes through our own tracer, not LangSmith. The runner never sets `LANGSMITH_TRACING` or `LANGCHAIN_TRACING_V2`.
- Advisories fixed in the pins: GHSA-3fx2-cqw9-xr3c (langgraph 1.2.14, langgraph-sdk 0.4.6), GHSA-47pj-3jcm-6whg (sqlite 3.1.1), GHSA-6hmw-9432-67qq (sqlite 3.1.2).

## Fidelity (R29, R30, R32)
- R29: a bounded relevance-check and rewrite adaptation of corrective RAG, not a reproduction of the CRAG paper. Omitted pieces are listed in the technique entry.
- R30: prompt-based self-checks. It is not Self-RAG; there are no trained reflection tokens.
- R32: adaptive routing by a model or rule choice between a fast path and a loop. Not validated against a published reference.
- Evidence for these is recorded per task; none is claimed here.
