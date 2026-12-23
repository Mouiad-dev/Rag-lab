# ADR-0038: Accuracy test runs and test sets

Date: 2026-12-19  
Status: accepted (owner, 2026-12-19); D2 replaced by D9 (owner request, 2026-12-23)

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

- **D9 Answer checks (2026-12-23, replaces D2).** After the search part, a test asks every dev and validation question through the same answer path as the Ask page (R02, with the controls of the person who started the test) and records three scores for the shown split:
  - *Faithfulness*: supported answers / answers with a usable verdict. The judge is `LlmJudge` with the `answer-support` rubric. A partly supported answer does not count. No usable verdict means no score.
  - *Sources correct*: citations that share at least half of the shorter text with a known right place / all citations, for answerable questions only. No model is used.
  - *Says "I don't know" right*: declined / questions that the files cannot answer. No model is used. A decline is `no_evidence`, `low_score` or `model_declined`. A reply that the app withheld (cut off, or without a source that can be checked) is not a decline: it stays in the denominator and has its own count and review text. So an answer in words such as "the text does not say", without a source, is withheld.
  - The answers always search by meaning (R02), as Ask does. The page says so when the test measured another search type.
  - The speed line shows the median time of the answered questions; declined ones are left out. Time to first token stays null.
  - The judge is the local chat model, so today it checks its own answers. The page says so, and names the model.
  - Results keep codes and counts only (`answers` in the results document): no question, answer or file text. Test questions are not written to the usage history.
  - An outage (no connection, server error, overload, missing model or adapter) fails the job, and it can be tried again. In the answer part, a timeout, a bad reply or any other error is recorded for its question; when the check itself fails, the answer is kept without a verdict. No new question starts 20 minutes after the job began, and an open call is stopped after 28 minutes; the rest are counted as not checked, never scored.
  - The job key has a test version (`a1`), so a set that was tested before this change can be tested once more. Older records stay search only.

## Consequences

- Test set discovery is read-only and scoped to the tenant and project in the authenticated context.
- Dataset questions and validation reasons are never logged or returned by discovery and estimate routes.
- The estimate route can be used before the start route is implemented; it performs no model call and no write.
- Operators must provision the same read-only test-set directory on API and worker hosts.

## Open items

- The worker start route and run lifecycle are defined in P11.6-03b.
- A test that succeeded is not run again for the same files and search type, also when the answer settings (model, longest wait) changed, or some or all questions failed (for example when the chat model never replies).
- In the search part, a timeout of the embedding model still fails the whole job.
- The review list shows at most 20 rows; the least serious ones are left out.
- If a worker stops after it saved a test but before the job is marked as done, the retry can save the test a second time, because the times differ.
- A second local judge model, so that a model does not check its own answers.
- Agreement of the judge with human labels is not measured (0 labels).
