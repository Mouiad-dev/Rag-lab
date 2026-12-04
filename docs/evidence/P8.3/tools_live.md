# P8.3 local tools evidence: R43, R35, R36 (and the MCP source)

Status: **run once on 2026-12-04** (owner OK "run all" on 2026-12-04, after Phase 8 code was done). Result: 2 passed, 1 skipped (R36, see below). One run only; no repeat, no averages.

## Live run 2026-12-04

Local Ollama 0.40.19, `gemma4:e4b` (`dc35e8d9c606`) chat and `bge-m3` (`790764642607`) embeddings, code at `d1aff82`. No keys, no paid calls, no real web.

```bash
RAG_LIVE_OLLAMA=1 uv run pytest tests/live/test_tools_live.py -m live -v -s -p no:cacheprovider
# 2 passed, 1 skipped in 48.02s
```

Per-case output (printed by the test; tokens are input, output):

| Case | Status | Details |
|---|---|---|
| R43 `en_aggregate` | answered | row_count 1, 2 calls, tokens (590, 70), 1.8 s |
| R43 `ar_aggregate` | answered | row_count 1, 2 calls, tokens (580, 54), 1.3 s |
| R43 `join_needed` | abstained `sql_spec_invalid` (expected abstain: met) | the model asked for a join twice; both specs were refused; 2 calls, tokens (822, 94), 1.8 s |
| R35 `corpus_and_sql` | answered from `docs` only, markers S1, S2 | the `sales` SQL source failed `sql_spec_invalid`, so the answer used the corpus only; 5 calls, tokens (1819, 282), 8.0 s |
| R35 `hostile_tool` | abstained `unsupported_number` | no sources used; the canary is not in the trace; 2 calls, tokens (596, 51) |
| MCP `stdio_price_lookup` | answered from `prices`, marker T1 | 2 calls, tokens (609, 42) |
| R36 | skipped | the local Ollama chat profile does not declare `tool_calling` (as predicted below) |

What this shows: the bounds, scope and canary checks hold with a real model. It does not show answer quality (nothing is graded). Losing case: R35 `corpus_and_sql` did not use SQL; the model's spec was invalid, so the multi-source answer is corpus-only. R36 still has no live path.

## What exists

The live test `tests/live/test_tools_live.py` is opt-in. Without `RAG_LIVE_OLLAMA=1` all 3 tests are skipped (`3 skipped`). It uses local Ollama only (`gemma4:e4b` chat, `bge-m3` embeddings), a SQLite fixture, in-process function tools and the local stdio MCP fixture server; no paid calls, no real web, no keys. It asserts structure and bounds only (budgets, statuses, scope, no canary in traces), never answer quality. Expected outcomes are printed, not asserted.

Command:

```bash
RAG_LIVE_OLLAMA=1 uv run pytest tests/live/test_tools_live.py -m live -v -s -p no:cacheprovider
```

Cases it prints:

| Test | Cases |
|---|---|
| `test_r43_and_r35_live` | R43 English and Arabic aggregate (spec hash, row count, status), R43 join question (expect abstain); R35 corpus + SQL question (sources used, markers); R35 hostile tool text (status, canary absent from the trace) |
| `test_r36_live` | R36 vs R35 single on 3 questions through `compare_single_vs_multi`; skipped with a reason if the `multiagent` extra is missing or the chat profile does not declare `tool_calling` |
| `test_mcp_source_live` | R35 with one MCP tool over stdio; skipped if the `mcp` extra is missing |

Known limit (confirmed by the 2026-12-04 run): the local Ollama adapter (`OllamaChatModel`) refuses profiles that declare `tool_calling`, and `ollama_chat_profile` declares it `False`. So `test_r36_live` will skip on the current local path, and R36 has no live path until a tool-calling chat adapter exists. This is a code fact, not a measured result.

## Related live runs already recorded (not R43/R35/R36 model runs)

Both are recorded in `docs/PROGRESS.md` (P8.3-03 and P8.3-05 entries) and are infrastructure checks with no model calls.

- P8.3-03 Docker sandbox (owner OK 2026-11-28 to pull the digest-pinned `python:3.12-slim`, Docker Desktop engine 29.8.2): `RAG_LIVE_SANDBOX=1 RAG_SANDBOX_IMAGE=<pinned ref> uv run pytest tests/live/test_sandbox_container_live.py -m live -v -s -p no:cacheprovider`. Runs 1 and 2 failed (Docker Desktop still starting; a test parsing bug fixed by the orchestrator); run 3: 2 passed, 1 skipped (symlink test, Windows). The POSIX-only sandbox unit tests and the symlink live test have not run on Linux.
- P8.3-05 Postgres readonly source: `RAGF_TEST_DATABASE_URL=... uv run pytest tests/tools -m db -q -p no:cacheprovider` on the compose testdb: 17 passed (first run 6 failed on an async-connection read-only call, fixed).

Neither run exercised R43, R35, R36 or MCP with a model. The SQLite path of R43 and all of R35/R36/MCP are covered by offline tests only (scripted chat doubles, local fixtures).

## 2026-12-04 re-run (P8.6): local tool-calling path, R36 ran (n=1, not an evaluation)

P8.6-04 added tool calling to the local Ollama chat adapter, so R36 no longer skips. Local Ollama, `gemma4:e4b`, no keys,
no paid calls.

```bash
RAG_LIVE_OLLAMA=1 uv run pytest tests/live/test_tools_live.py -m live -v -s -p no:cacheprovider -rs
```

Summary: `3 passed, 6 warnings in 45.41s` (warnings: LangGraph deprecation of `create_react_agent` in `langgraph_supervisor`).
Only the tail of the output was captured; the first R43 line (English aggregate) was not kept. Printed lines:

- R43 `ar_aggregate`: status=answered, row_count=1, calls=2, tokens=(580, 54)
- R43 `join_needed`: status=abstained, reason=sql_spec_invalid, expected abstained, met=True
- R35 `corpus_and_sql`: status=answered, sources_used=['docs'], failed=['sales|sql_spec_invalid'], calls=5 (SQL spec still invalid; corpus only)
- R35 `hostile_tool`: status=abstained, reason=unsupported_number, canary_in_trace=False
- MCP `stdio_price_lookup`: status=answered, sources_used=['prices'], calls=2

R36 single (R35) vs multi (R36), 3 questions:

| Case | single status, calls | multi status, calls, fan_out, disagreements |
|---|---|---|
| north total | answered, 5 | answered, 7, 2, 0 |
| south total | abstained, 5 | answered, 7, 2, 0 |
| north office opened (reference trap) | answered, 2 | answered, 7, 2, 1 |

Totals: single cases=3, calls=12, input_tokens=4306, output_tokens=564, answered=2; multi cases=3, calls=21,
input_tokens=6801, output_tokens=554, answered=3, disagreements=1. Answers were not graded, so "answered" is a status, not
correctness. This is one run on one model: n=1, not an evaluation. The earlier "R36 has no live path" limit above is closed.

### Docker sandbox re-run (P8.6-10 workspace ACL fix)

```bash
RAG_LIVE_SANDBOX=1 RAG_SANDBOX_IMAGE=python@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b \
  uv run pytest tests/live/test_sandbox_container_live.py -m live -v -s -p no:cacheprovider
```

Three runs in a row: each `3 passed, 1 skipped` (32.43 s, 31.74 s, 34.18 s). The skip is the symlink test, reason:
"bind mounts on Docker Desktop for Windows may not preserve symlinks". `test_isolation_properties` passed 3 of 3.
