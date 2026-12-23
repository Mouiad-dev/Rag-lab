# ADR-0038: Accuracy test runs and test sets

Date: 2026-12-19  
Status: accepted (owner, 2026-12-19)

## Context

The v1.2 Accuracy page needs a safe way to discover project test sets and preview a run's cost before a later task adds execution. Test sets are operator supplied evaluation datasets. Project scope comes from the authenticated request, and estimates must not call a model or write data.

| Roadmap step | Scope |
| --- | --- |
| P11.6 | Project test sets, estimates, and retrieval test runs |

## Decision

- **D1 Test run storage.** Test runs use the frozen runner (`run_experiment`) and the existing experiment store. No new table is added.
- **D2 Retrieval only.** v1.2 tests measure retrieval only. There are no judge runs, so Faithfulness, Sources correct, “I don't know” and speed are shown as “not recorded”.
- **D3 Operator supplied datasets.** Test sets are `rag-foundry.eval-dataset` files under `RAG_FOUNDRY_TEST_SETS_DIR/<tenant_id>/<project_id>/*.json`. The directory must be mounted on both the API host and the worker host. When the variable is unset, there are no test sets.
- **D4 Technique selection.** The caller's effective `search_by` control selects the technique: meaning uses R02 with `{k: 5}`, words uses R03 with `{k: 5}`, and both uses R06 with `{k: 5, branch_k: 10}`.
- **D5 Splits.** UI runs use dev and validation. Held-out cases never run from the UI.
- **D6 Estimate and gates.** R02 and R06 estimate `worst_case_embed_cost` for all run questions. R03 has a bound of `"0"`. The profile is the worker's embedding profile. Gates run in this order: `paid_calls_off`, `cost_unbounded`, `monthly_cap_reached` using `ControlsMonthlyCap` and `run_usage.cap_spent`, then `test_runs_local_only` whenever the profile is non-local. The v1.2 worker refuses non-local profiles for every technique.
- **D7 Estimate confirmation.** Start requires the client to echo the confirmed estimate. Any change returns 409 `estimate_changed`.
- **D8 Permissions.** Only a project admin may estimate or start a test, following the re-index permission rule. Members may read `/accuracy` and the test-set list. Members receive 403 `forbidden` on estimate and start.

## Consequences

- Test set discovery is read-only and scoped to the tenant and project in the authenticated context.
- Dataset questions and validation reasons are never logged or returned by discovery and estimate routes.
- The estimate route can be used before the start route is implemented; it performs no model call and no write.
- Operators must provision the same read-only test-set directory on API and worker hosts.

## Open items

- The worker start route and run lifecycle are defined in P11.6-03b.
- Judge metrics remain outside v1.2.
