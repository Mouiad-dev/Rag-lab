# ADR-0036: Cost estimate and usage ledger

Date: 2026-12-15
Status: proposed

## Context

P11.4 adds cost estimates, usage reporting and a monthly cap port to the run flow. The estimate must bound the model work a run may request, and recorded usage must stay scoped to its tenant and project. The design supports the self-hosted local path, where model cost is zero.

| Roadmap step | Scope |
| --- | --- |
| P11.4 | Cost estimates, run usage ledger, monthly cap port and usage retention |

## Decision

- **D1 Estimates.** An estimate is an upper bound for each stage, never a guess. `understanding` (R02 only) is `worst_case_embed_cost(embed_profile, [question])` multiplied by `run.max_attempts`. `generating` is `worst_case_chat_cost(chat_profile, R, answer.max_output_tokens)` multiplied by `run.max_attempts`. `R` is the largest request the run can send: for R02, the active grounded template plus `k` evidence blocks whose text totals `4 × max(answer.max_evidence_chars, longest chunk of the index version)` UTF-8 bytes; the evidence gate always keeps the first hit, and one Unicode code point uses at most four UTF-8 bytes. For R01, `R` is the ungrounded request. `retrieving`, `picking` and `checking_citations` make no model calls and cost 0. Local profiles cost 0. If a rate is missing, that step's estimate and the total are `null`. Displayed token counts use the same bytes-as-tokens bound as the budget.
- **D2 Money and wire format.** Represent money as Python `Decimal` and SQL `numeric`. On the wire, use `UsdString` from `rag_foundry_contracts.run_events`. The server computes percentages as integers using half-up rounding; the web client only formats them.
- **D3 Ledger schema.** Migration `0025_run_usage` creates `run_usage_runs`, with one row per run: tenant, project, run id, actor, technique id, status, question preview (first 160 code points), `estimated_max_usd` nullable, `cost_usd` nullable and `created_at`. It also creates `run_usage`, with one row per stage: step, nullable provider, nullable `model_profile_id`, local, input and output tokens, cached tokens, nullable `cost_usd`, nullable `estimated_max_usd` and `created_at`. Usage rows cascade on deletion of their run.
- **D4 Persistence.** When a run ends, the runner persists usage in its own short write UoW after all model calls. Persist usage for answered, abstained, ungrounded and failed runs; cancellation is best effort. A failed write must not fail the answer: log only an error code and add the response warning `usage_not_recorded`.
- **D5 Visibility.** Members can see only their own runs. A member requesting `who=all` receives 403 `forbidden`. Admins choose `mine` or `all`. Monthly cap figures are project-wide totals shown to everyone.
- **D6 Calendar boundaries.** Days and months use UTC.
- **D7 Monthly cap port.** Define `MonthlyCapSource.monthly_cap(scope) -> Decimal | None`. `NoMonthlyCap` returns `None` until P11.5. Check the cap in precheck and during a run whenever any step is non-local. If the total is unknown while a cap applies, return 409 `cost_unbounded` with a plain message. If month spent plus the total exceeds the cap, return 409 `monthly_cap_reached` with a plain message. Month spent is the project total for the current UTC month of `coalesce(cost_usd, estimated_max_usd)`. `LocalRunner` currently refuses paid models (`non_local_model`), so this check cannot trigger for API runs yet.
- **D8 Retention.** Provide CLI command `rag-foundry-usage purge` to delete runs older than `RAG_FOUNDRY_USAGE_RETENTION_DAYS`, default 400 and limited to 30–3650 days. There is no scheduled job.
- **D9 Indexing costs.** Do not record file preparation (index embedding) costs because worker usage is not persisted. The Cost page shows Free for a local embedding profile; otherwise it shows “Not recorded yet”.
- **D10 Estimate endpoint.** The estimate endpoint accepts the run body, makes no model call and writes nothing. It uses the same scope and request errors as a run.

## Consequences

- Estimates, usage and cap checks have one shared design for later P11.4 implementation tasks.
- Run usage remains attributable to its tenant, project, actor, technique and stage, while members see only their own runs.
- Monthly cap enforcement cannot block current API runs while `LocalRunner` refuses paid models; `NoMonthlyCap` also leaves cap configuration to P11.5.
- Indexing usage is absent until worker usage persistence is designed.

## Open items

- Which user time zone should be used for days?
- Should question text be stored at all? The owner must decide.
- Should a per-run `RunBudget` be sized from the cap remainder (P11.5)?
- How should indexing usage be recorded?
- Should usage purge be scheduled?

## Result (filled by coder)

- Files changed: `docs/decisions/ADR-0036-cost-estimate-and-usage-ledger.md`.
- Commands and results:
  - `$env:UV_CACHE_DIR = Join-Path $env:TEMP 'raglab-codex-uv-cache'; uv run python scripts/tasks.py check` — exit 1. `scripts/verify_package.py` stopped with `RecursionError` while decoding a JSON array, before doc link checks.
  - `$env:UV_CACHE_DIR = Join-Path $env:TEMP 'raglab-codex-uv-cache'; $baseTemp = Join-Path $env:TEMP 'raglab-codex-pytest'; uv run pytest tests -p no:cacheprovider --basetemp $baseTemp` — exit 1 during collection: 5,273 items collected, with one error because `passlib` is unavailable when importing `tests/security/test_jwt_sessions.py`.
- Deviations: No implementation deviations. The repository check and pytest could not complete successfully for the errors above.
