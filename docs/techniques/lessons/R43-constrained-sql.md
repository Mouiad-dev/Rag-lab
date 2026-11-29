# R43: constrained SQL retrieval (adaptation)

## Method and implementation

R43 answers factual aggregate questions from a structured table without letting a model write SQL. The model fills one typed `QuerySpec` (a view from the catalogue, selected columns or aggregates, filters, grouping, ordering) as JSON. Our code validates it, compiles it with SQLAlchemy Core for the target dialect, binds every value as a parameter, always adds the tenant and project predicates from the run scope, and runs it on a readonly source (SQLite `mode=ro` with an authorizer, or a Postgres readonly role). Scope columns and base tables are hidden from the model's view of the catalogue. The workflow is plan, run, answer. See [ADR-0026](../../decisions/ADR-0026-tools-and-data.md) (D3, D4).

## Fidelity

Adaptation. There is no published method behind this; it is a typed-spec design, not text-to-SQL. Exact differences from free text-to-SQL:

- the model never writes SQL; it writes a QuerySpec, and an invalid spec gets one retry with the error code only (`max_invalid` default 1);
- one view per query, no joins, no subqueries (a question that needs a join abstains);
- allowlisted aggregates only; row and cell caps; a deadline; at most 20 rows shown to the answer model by default;
- the answer model gets rows as JSON values and must cite `[Qn]`.

## Number check and its limits

After the answer model writes, a deterministic check requires every number in the answer to come from the rows, the row count, a filter value or a rounding of a row value to the answer's decimals. It drops `[Qn]` markers, maps Arabic-Indic digits and the Arabic decimal and thousands separators, keeps the sign, and refuses exponent or letter-glued forms such as `1.2e9` or `5k`. Known limits, as recorded when it was built:

- numbers written as words are not checked;
- a model-written filter value counts as supported, so a number copied into a filter passes;
- a number glued to an Arabic proclitic letter is refused, which is a false abstain.

## Offline cases and evidence

Success (scripted chat, SQLite fixture, `tests/answering/test_sql_retrieval.py`): `sum(amount)` for region north returns one row, `30`, citing `[Q1]`; the trace shows 1 plan call and 1 answer call, the spec and SQL hashes, and only the run tenant's rows (the other tenant's `1000` never appears). The Arabic group-by case returns only the run tenant's regions (north 30, south 5, one Arabic region 7).

Losing cases (also offline): an invented number abstains `unsupported_number`; a dropped minus sign is unsupported; `1.2e9` and `5k` are unsupported; zero rows abstain `no_rows`; an invalid view name abstains after the retry with at most `2 + max_invalid` model calls; a budget of 1 call abstains `budget_exhausted`. A resumed run whose rows changed abstains `source_changed`. The scripted chat proves the checks, not that a real model writes good specs.

Live evidence: **pending**. No model has run R43 live (owner deferred live runs until Phase 8 is done, 2026-11-28); see [evidence](../../evidence/P8.3/tools_live.md). The Postgres source has a recorded db-test run (17 passed on the compose testdb) that involves no model.

## Limits

Single view, no joins. Raw SQL on Postgres can still switch the session tenant setting; row-level security guards the compiled path only (recorded honestly in the db tests). Expressiveness grows only by extending `QuerySpec` with tests. A readable answer is not proof the spec asked the right question.

## What validation needs

A labelled set of aggregate questions in Arabic and English, including ones that need a join or a missing column and must abstain; per-case spec, rows and answer; a human check of whether the spec matches the question; failures reported separately from quality; the live local run first, then any paid model with an agreed budget.
