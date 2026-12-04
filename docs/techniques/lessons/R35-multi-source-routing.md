# R35: multi-source routing (adaptation)

## Method and implementation

One question goes to one to three configured sources: corpus retrievers, constrained SQL (R43 helpers), read-only tool sources, and public web only through the R44 `WebGate`. A router prompt picks source ids and fills tool arguments; our code runs each source with the caller's scope. Evidence keeps its type and label: markers `[S]` corpus, `[Q]` SQL, `[T]` tool, `[W]` web, each with tenant, project, fetch time or index version. The answer may cite only those markers and only numbers present in the cited evidence, or the run abstains. Failed sources are listed with a code. Nodes: route, gather, answer.

## Fidelity

Adaptation (router plus evidence fusion); not a published method. Exact differences and limits:

- only read-only tools; a write tool is rejected by the config and again by the service (v1 has no approvals);
- freshness is shown on each item and never resolved: if sources disagree the answer must say so, and there is no cross-source conflict resolution;
- web (owner decision D7, [ADR-0026](../../decisions/ADR-0026-tools-and-data.md)) goes only through `WebGate`, so the query is built from the user question by the privacy minimiser, never written by the router; the default policy and source-only mode make no web call;
- resume never repeats web: a run whose route includes web ends `source_changed` without a gate call; read-only tools are called again on resume, and a changed evidence hash also ends `source_changed`;
- checkpoint notes hold the route, SQL specs and evidence hashes, plus per tool its id and `args_sha256`. Model-written tool arguments are kept only when no 8-character window of a string value occurs in the question. Remaining risk: arguments that paraphrase the question can still reach the notes (never the trace);
- a route containing a scope, tenant, project or actor key at any depth is rejected; scope and `actor` come from the run, and `actor` is a required keyword;
- tool results and MCP server metadata are untrusted: operator-pinned descriptors replace server text, results are capped and enter the model only as JSON strings.

## Offline cases and evidence

Success (`tests/answering/test_multi_source.py`, scripted chat): a corpus plus SQL question is routed to both sources and cited with `[S1]` and `[Q1]`, with type and freshness on each item. Hostile tool text reaches the model only inside a JSON string. Oversized Arabic tool text is trimmed (`evidence_trimmed`) and the stored output stays under the 64 KiB state cap. A resume after a crash in `answer` gives the same answer, and the question canary stays out of notes and trace.

Losing cases (offline): an unknown source id retries once with the code only, then `route_invalid`; a tool scope mismatch is listed as a failed source while other sources still answer; a number found only in SQL rows but cited as corpus is unsupported; missing or unknown markers abstain; changed evidence on resume abstains `source_changed`; the default policy makes 0 web calls. Scripted chat shows the checks work, not that a real model routes well.

Live evidence: **pending**. No model has run R35 live (owner deferred live runs until Phase 8 is done, 2026-11-28); see [evidence](../../evidence/P8.3/tools_live.md). The MCP source (official `mcp` SDK, stdio and streamable HTTP, all redirects refused, schema pinned by hash, server descriptions never passed through) has offline tests with a local fixture server only.

## Limits

Routing quality of a small local model is unmeasured. Freshness is only displayed. MCP servers run on the host, not inside the sandbox. Approvals are not persistent or single-use, so write tools are out of scope. No API or UI wiring yet.

## What validation needs

Labelled multi-source questions in Arabic and English, including unanswerable and conflicting ones; per-case routed sources, failures, citations and cost; a check that scope isolation holds across sources; a human review of conflict statements; the local live run first, then any paid model with an agreed budget.
