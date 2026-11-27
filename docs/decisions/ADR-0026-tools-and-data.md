# ADR-0026: Tools and data access (constrained SQL, MCP, tool framework, web source)

Date: 2026-11-28
Status: proposed

## Context
Phase P8.3 adds model-facing tools (R43 SQL, R36 tools, R35 web). Tool names, descriptions and results are untrusted input. SELECT/LIMIT or SQLAlchemy alone do not make SQL safe (PROJECT_ARCH section 12).

## Decision
- D3 (owner, 2026-11-28; P8.3-04): the model never writes SQL. It fills a typed `QuerySpec`; `packages/tools` builds the query with SQLAlchemy Core `table()/column()/select()` from catalogue names only, binds every value as a named parameter (never inlined), always ANDs tenant and project predicates, and compiles per dialect (`sqlite`, `postgresql`). No joins or subqueries in v1. DB-level defence stays: readonly connection (`mode=ro`, `query_only`), a deny-by-default authorizer (base tables readable only through their catalogue view), an allowlisted function set, a progress-handler deadline, row and cell caps.
- D4 (P8.3-05): Postgres analytics source behind the same compiler, with a separate readonly role and statement timeout.
- D5 (P8.3-07): MCP client/server as a tool source; tool metadata treated as untrusted.
- D6 (P8.3-09): R36 tool framework with approvals bound to canonical arguments.
- D7 (P8.3-08): web retrieval as an R35 source, separate from original text; source-only mode makes no web calls.
D4-D7 are recorded here as direction only and are decided in their own tasks.

- **Layering (narrows ADR-0015 D3).** `rag_foundry_tools.sql` may import SQLAlchemy Core for query building and dialect compilation only (`sqlalchemy` expression names, `sqlalchemy.sql`, `sqlalchemy.dialects`). It never imports engines, connections, sessions, the ORM, pools, `text()` or asyncio extensions, and never touches application persistence; execution uses stdlib `sqlite3` and, for Postgres, a separate readonly analytics datasource. `tests/repo/test_layering.py` enforces this. Everywhere else, only the storage package imports SQLAlchemy.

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
