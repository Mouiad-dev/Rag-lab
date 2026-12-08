# RAG Foundry handbook: what we built, as a flow

Status: written 2026-12-08 from the code at commit a68f8e8 (branch `p1/toolchain-and-skeleton`). File and line references were checked against that tree; they can drift as the code changes. Status words follow [PROGRESS.md](../../PROGRESS.md): planned, implemented, tested, live-run (n=1) and benchmarked are different things, and nothing here is benchmarked.

This handbook is the long reference. It is also the source for the narrated course video. Read it top to bottom once, then use it as a lookup.

## How each part is organized

Every phase follows the same order:

1. **Goal**: what the phase is for.
2. **Flow**: numbered steps and a mermaid diagram.
3. **Each step and technique**: the problem, the algorithm step by step (with formulas where they matter), a small worked example, what is stored (tables, columns, object keys), key code with `file:line` and why those lines matter, the tests that prove it, when it loses, and open items.

## Parts

| Part | Covers |
|---|---|
| [1. The whole app, Phase 1 and Phase 2](01-whole-app-phase-1-2.md) | The A-to-Z flow, architecture and package layering, the tech stack and why each piece was chosen, all database tables, tooling/CI/contracts/plugin registry, the provider layer (ports, adapters, retries, budgets, ledger, keys) |
| [2. Phase 3 and Phase 4](02-phase-3-4-ingestion-chunking.md) | Upload and dedup, extraction views, Arabic/English normalization with offset maps, source anchors, the minimal index (C05, R01, R02 on pgvector), the cited thin slice, runtime settings and unit of work, then every chunker C01-C21 |
| [3. Phase 5 and Phase 6](03-phase-5-6-retrieval-evaluation.md) | BM25, PostgreSQL FTS, learned sparse, hybrid and fusion, MMR, filters, self-query, query transforms, reranking, then the evaluation harness, context retrieval, compression and packing, citation checks, conversation, cross-language, judges and cost/latency |
| [4. Phase 7 and Phase 8](04-phase-7-8-knowledge-agents-jobs.md) | Plugin system v1, GraphRAG, RAPTOR, KAG, CAG and the caches, research tracks, then LangGraph workflows, agentic retrieval, constrained SQL, MCP, multi-agent, the per-run sandbox, durable jobs (Postgres and Temporal) and the Tech Scout |
| [5. Phase 9 and Phase 10](05-phase-9-10-ui-security-release.md) | The web UI screen by screen, streaming with replay, then the security pass, real authentication, requester != approver, quickstart, docs and release engineering, with an honest release status |

## Related

- [Remaining work](../../plan/REMAINING_WORK.md)
- [Roadmap](../../plan/ROADMAP.md)
- [Architecture summary](../../architecture/SUMMARY.md)
- [Technique lessons](../../techniques/lessons/INDEX.md)
