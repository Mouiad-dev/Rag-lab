# P11.6 evidence: accuracy

Status: built 2026-12-20 on branch `v1.2/calm-ui-and-login` (not pushed, no PR yet). Decision record: [ADR-0038](../../decisions/ADR-0038-accuracy-test-runs.md), accepted by the owner on 2026-12-19. Owner decision 2026-12-19: only project admins may estimate or start tests.

## What was built

- Commits: 748f35e (P11.6-01 overview and specs), df81d45 (02 ADR-0038, test sets, estimate), 2d41002 (03a `experiment.run` worker job), 42507f3 (03b start route), 31dc972 (04 web `/accuracy` page), 4a3074d (05 "Run a test" dialog).
- Endpoints: accuracy read routes, a test estimate route and a start route (`POST accuracy/tests`: admin only, the server recomputes the estimate with a shared helper, 409 when blocked or `estimate_changed`, idempotent `experiment.run` enqueue, scoped to tenant and project).
- Job: `experiment.run` in the worker.
- Page: `/accuracy` (latest test cards, trend with a table view and gaps, review table, loading, empty and error states, en and ar).
- Dialog: "Run a test" (admins only; pick a test set, see the estimate, confirm; a 409 `estimate_changed` asks again; follows the job until it ends and refreshes Accuracy).
- Review rounds: 01, 02, 03a, 04 and 05 each needed 2 rounds; 03b was approved in round 1 (the shared estimate helper was added after).

## Shown from records

- Hit rate, recall and nDCG at 5, and MRR.
- Review rows (follow the selected search type; the table shows "Search says" and the judge note when one exists).
- The trend shows "Found in top 5".

## Not recorded, shown as "Not recorded"

- Faithfulness, sources correct, "I don't know" right, and speed. The records do not hold answer quality, so no judge ran and the page shows "Not recorded" for these.

## Run a test

- The estimate comes first; the test starts only after an explicit confirm.
- Local models only; `held_out` never runs; the D8 rule from ADR-0038 is the one implemented.
- No test sets are shipped. The operator adds files under `RAG_FOUNDRY_TEST_SETS_DIR/<tenant>/<project>/` (mounted on the API and worker hosts).
- No live model run of a test was done.

## Commands and results (orchestrator, 2026-12-20, at aad7b40)

- `uv run python scripts/tasks.py check`: exit 1, 1 failed, 5427 passed, 224 skipped in 740 s. The one failure is `tests/ingestion/test_extract_html.py::test_pathological_inputs_finish_quickly`, a timing test unchanged since P9.2b. Rerun alone, `uv run pytest tests/ingestion/test_extract_html.py -q -p no:cacheprovider`: 48 passed. Recorded as load-related flakiness, not fixed.
- Web: `npm.cmd test` 42 files, 607 tests passed.
- Not run: `-m db` (Docker cannot start). It covers migration 0026 and `tests/storage/test_sql_experiment_run_job.py`.
- Not recorded here: the web `typecheck`, `lint`, `format:check` and `check:api` results; per-spec results are in the Result sections of `docs/tasks/P11.6-01..05`.
- Later commits on the branch (not P11.6): bbe8883 (P11.7 specs), abab44d (P11.7-00 ADR-0034), aad7b40 (P11.7-01 cipher). P11.8 specs are written, not committed.

## Open items (from ADR-0038)

- Judge runs (answer quality) are not built.
- Paid embedding test runs are not built.
- Question text is not in the review table.
- Arabic strings need native-speaker review.
- `-m db` is pending (Docker).
- Load-related flaky timing test `test_pathological_inputs_finish_quickly`.
- No manual browser check and no live run.
