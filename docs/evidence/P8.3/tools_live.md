# P8.3 local tools evidence: R43, R35, R36 (and the MCP source)

Status: **not run yet** (owner deferred live runs until Phase 8 is done, 2026-11-28). There are no live numbers for these cases: no model calls, tokens, wall times or outputs have been recorded for R43, R35, R36 or the MCP case.

## What exists

The live test `tests/live/test_tools_live.py` is written and was collected only; it was never run with the flag. Without `RAG_LIVE_OLLAMA=1` all 3 tests are skipped (`3 skipped`). It uses local Ollama only (`gemma4:e4b` chat, `bge-m3` embeddings), a SQLite fixture, in-process function tools and the local stdio MCP fixture server; no paid calls, no real web, no keys. It asserts structure and bounds only (budgets, statuses, scope, no canary in traces), never answer quality. Expected outcomes are printed, not asserted.

Command for the owner or orchestrator when live runs are allowed again:

```bash
RAG_LIVE_OLLAMA=1 uv run pytest tests/live/test_tools_live.py -m live -v -s -p no:cacheprovider
```

Cases it will print:

| Test | Cases |
|---|---|
| `test_r43_and_r35_live` | R43 English and Arabic aggregate (spec hash, row count, status), R43 join question (expect abstain); R35 corpus + SQL question (sources used, markers); R35 hostile tool text (status, canary absent from the trace) |
| `test_r36_live` | R36 vs R35 single on 3 questions through `compare_single_vs_multi`; skipped with a reason if the `multiagent` extra is missing or the chat profile does not declare `tool_calling` |
| `test_mcp_source_live` | R35 with one MCP tool over stdio; skipped if the `mcp` extra is missing |

Known limit before any run: the local Ollama adapter (`OllamaChatModel`) refuses profiles that declare `tool_calling`, and `ollama_chat_profile` declares it `False`. So `test_r36_live` will skip on the current local path, and R36 has no live path until a tool-calling chat adapter exists. This is a code fact, not a measured result.

## Related live runs already recorded (not R43/R35/R36 model runs)

Both are recorded in `docs/PROGRESS.md` (P8.3-03 and P8.3-05 entries) and are infrastructure checks with no model calls.

- P8.3-03 Docker sandbox (owner OK 2026-11-28 to pull the digest-pinned `python:3.12-slim`, Docker Desktop engine 29.8.2): `RAG_LIVE_SANDBOX=1 RAG_SANDBOX_IMAGE=<pinned ref> uv run pytest tests/live/test_sandbox_container_live.py -m live -v -s -p no:cacheprovider`. Runs 1 and 2 failed (Docker Desktop still starting; a test parsing bug fixed by the orchestrator); run 3: 2 passed, 1 skipped (symlink test, Windows). The POSIX-only sandbox unit tests and the symlink live test have not run on Linux.
- P8.3-05 Postgres readonly source: `RAGF_TEST_DATABASE_URL=... uv run pytest tests/tools -m db -q -p no:cacheprovider` on the compose testdb: 17 passed (first run 6 failed on an async-connection read-only call, fixed).

Neither run exercised R43, R35, R36 or MCP with a model. The SQLite path of R43 and all of R35/R36/MCP are covered by offline tests only (scripted chat doubles, local fixtures).
