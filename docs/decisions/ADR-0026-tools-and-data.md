# ADR-0026: Tools and data access (constrained SQL, MCP, tool framework, web source)

Date: 2026-11-28
Status: accepted

## Context
Phase P8.3 adds model-facing tools (R43 SQL, R36 tools, R35 web). Tool names, descriptions and results are untrusted input. SELECT/LIMIT or SQLAlchemy alone do not make SQL safe (PROJECT_ARCH section 12).

## Decision
- D3 (owner, 2026-11-28; P8.3-04): the model never writes SQL. It fills a typed `QuerySpec`; `packages/tools` builds the query with SQLAlchemy Core `table()/column()/select()` from catalogue names only, binds every value as a named parameter (never inlined), always ANDs tenant and project predicates, and compiles per dialect (`sqlite`, `postgresql`). No joins or subqueries in v1. DB-level defence stays: readonly connection (`mode=ro`, `query_only`), a deny-by-default authorizer (base tables readable only through their catalogue view), an allowlisted function set, a progress-handler deadline, row and cell caps.
- D4 (P8.3-05): Postgres analytics source behind the same compiler, with a separate readonly role and statement timeout.
- D5 (owner, accepted 2026-11-28; P8.3-07/08): MCP client as a tool source over the official `mcp` SDK extra (stdio + streamable HTTP); tool metadata treated as untrusted. Decided below.
- D6 (owner, accepted 2026-11-28; P8.3-10): R36 on the `langgraph-supervisor` package (optional extra); tool approvals are bound to canonical arguments (P8.3-07). Decided below.
- D7 (owner, accepted 2026-11-28; P8.3-09): web retrieval as an R35 source only through the R44 `WebGate` and query minimiser, separate from original text; the default policy and source-only mode make no web calls; a resumed run never calls the gate again.
Status note: the owner accepted D5, D6 and D7 on 2026-11-28; D3 was recorded as an owner decision the same day. Open risks stay as listed under each decision.

- **Layering (narrows ADR-0015 D3).** `rag_foundry_tools.sql` may import SQLAlchemy Core for query building and dialect compilation only (`sqlalchemy` expression names, `sqlalchemy.sql`, `sqlalchemy.dialects`). It never imports engines, connections, sessions, the ORM, pools, `text()` or asyncio extensions, and never touches application persistence; execution uses stdlib `sqlite3` and, for Postgres, a separate readonly analytics datasource. `tests/repo/test_layering.py` enforces this. Everywhere else, only the storage package imports SQLAlchemy.

- **D5 (owner, 2026-11-28; P8.3-08): MCP client.** Official SDK `mcp==1.30.0` (MIT, PyPI metadata checked 2026-11-28; latest 1.x; 2.x exists and is not used) as optional extra `rag-foundry-tools[mcp]`, locked in `uv.lock`; no already-locked package changed version (new transitive packages: attrs, cffi, cryptography, httpx-sse, jsonschema(+specifications), pycparser, pyjwt, pywin32, referencing, rpds-py, sse-starlette). Only `rag_foundry_tools.mcp` imports `mcp` (enforced in `tests/repo/test_layering.py`).
- **D6 (owner, 2026-11-28; P8.3-10): R36 framework.** `langgraph-supervisor==0.0.31` (MIT per the PyPI metadata and the repository LICENSE, "Copyright (c) 2025 LangChain, Inc."; released 2025-11-19; latest on PyPI 2026-11-28; requires `langgraph>=1.0.2,<2` and `langchain-core>=1.0.0,<2`) as optional extra `rag-foundry-answering[multiagent]`, locked in `uv.lock`. `uv lock` added only `langgraph-supervisor`; no already-locked package changed (langgraph 1.2.24, langchain-core 1.8.5, langgraph-prebuilt 1.1.3 unchanged). **The authors' recommendation:** the package README now says they "recommend using the supervisor pattern directly via tools rather than this library for most use cases" and that the library is only kept compatible with LangChain 1.0; the owner chose it anyway. The package is lightly maintained, so R36 uses only `create_supervisor(agents=[], tools=[...])`; swapping to a hand-written tool loop would only touch `multi_agent.py`. The supervisor graph is compiled with no checkpointer and runs only inside the `run_specialists` node; its model is `ChatPortChatModel` over our chat port (budgeted, so every call counts against `limits.max_model_calls`; the model must declare `tool_calling`). `langchain_core` and `langgraph_supervisor` are imported only by `chat_port_model.py` and `multi_agent.py` (enforced in `tests/repo/test_layering.py`). `create_react_agent` (used inside the package) emits a LangGraph deprecation warning; it is not ours to fix.
  - Transports: stdio and streamable HTTP. Server command, args, env names and URLs come from operator config only, never from model or user input; no shell. Servers run on the host; running them inside the sandbox port is a later step.
  - Pinning: only operator-allowlisted tools are exposed, as the operator's own `ToolDescriptor` (own schema and description). The server schema is compared by `schema_sha256` after removing the non-validating `title`/`description` keys (root and per property), so hostile free text neither passes through nor needs to be pinned. Mismatch -> `tool_schema_changed` and the tool is disabled. Re-checked on `notifications/tools/list_changed` and before every call; a failed re-list fails closed. Calls go through `guard_call`; `isError` -> `tool_failed`; text content only; size capped.
  - stdio env: the child gets the declared `env_names` (values from the caller-resolved `SecretStr` mapping) plus the SDK `get_default_environment()` list intersected with the parent env. Windows: APPDATA, HOMEDRIVE, HOMEPATH, LOCALAPPDATA, PATH, PATHEXT, PROCESSOR_ARCHITECTURE, SYSTEMDRIVE, SYSTEMROOT, TEMP, USERNAME, USERPROFILE. Other OS: HOME, LOGNAME, PATH, SHELL, TERM, USER. The child stderr goes to the null device.
  - HTTP URL allowlist: `url` must match an operator `allowed_prefixes` entry on exact scheme, host and port and on a path-segment prefix; `https` only, except `http` for `localhost`, `127.0.0.1`, `::1`; no userinfo, query, fragment, `..`, `%` or `//`; checked at config construction, before any socket. No OAuth. Auth header value comes only from the caller secret mapping and is never logged. Connect and read timeouts apply. `trust_env=False` (no proxy or CA environment variables).
  - Redirects: in 1.30.0 `streamable_http_client(url, http_client=...)` replaces `httpx_client_factory` (kept only on the deprecated `streamablehttp_client`), and the SDK follows same-origin 307/308 redirects itself, ignoring `follow_redirects`. The client therefore carries a response hook that refuses every 3xx (including 304, there is no caching) before the SDK sees it; the open or call fails with `tool_failed` and the Location target is never requested.
  - Risks: the server can change a schema between the pre-call check and the call; this cannot be closed on the client side. The SDK is a large dependency tree; a server can still return hostile result text (untrusted, capped, `untrusted=True`); host-run servers are not sandboxed; the idle GET stream of a stateful HTTP server is subject to the read timeout (SDK reconnects).

## Alternatives
- Model-written SQL validated by `sqlglot` or `pglast`: rejected; parser/dialect gaps become bypass risks and it adds a dependency.
- Free text-to-SQL with only a readonly role: rejected; no structural scope or function control.

## Consequences
- New workspace member `rag-foundry-tools`; no new third-party version (SQLAlchemy 2.1.6 already locked).
- Expressiveness is limited (single view, no joins); extending it means extending `QuerySpec`, with tests.
- Errors are code-only (no SQL, values or paths). Lineage carries spec and SQL hashes.
- The SQLite busy-timeout lock wait happens at connect/execute outside the progress-handler deadline; it maps to `sql_unavailable`, not `sql_timeout`.
- Rollback: remove the package; nothing else depends on it yet.

## Evidence
- `tests/tools` (spec denials, authorizer defence in depth, scope isolation, bounds, determinism). Mutation checks: dropping scope predicates, allowing READ unconditionally and inlining literals each fail tests.
- SQLite `set_authorizer` and `set_progress_handler` behaviour checked against the Python sqlite3 docs; uncertainty: Python 3.12 (container) was not run locally.
