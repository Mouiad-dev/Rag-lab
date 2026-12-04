# P8.1 live run: R29, R30, R32 on local Ollama

Status: **run 2026-11-27** by the orchestrator on the owner's machine (local Ollama `gemma4:e4b` chat, `bge-m3` embeddings; no keys, no paid calls, no download). One small, hand-made fixture; these are structural observations, not a benchmark and not validation.

## Command (local Ollama only, no keys, no paid calls)

```bash
RAG_LIVE_OLLAMA=1 uv run pytest tests/live/test_workflows_live.py -m live -v -s -p no:cacheprovider
```

Needs the local models `gemma4:e4b` (chat) and `bge-m3` (embeddings), already pulled; no download.

## What the test prints (all structural, no quality assertion)

- R29: `recovery_en`, `recovery_ar` (the first retrieval is replaced by distractor chunks by a wrapper, so the grader must reject it and the rewrite must find the fact) and `unanswerable` (dense retrieval, out-of-corpus question): status, workflow status, decisions, calls by role, model calls, wall time.
- R30: six hand-labelled single-claim cases (4 English, 2 Arabic; 3 gold supported, 3 gold unsupported) with a forced generator reply and the real judge; the `judge_confusion` result (false-positive rate); one two-claim answer that shows drop or abstain.
- R32: the 12 labelled cases of `tests/answering/fixtures/r32_routes.json` end to end: route, rule, status, model calls per case; route accuracy, fallback rate, confusion, model calls per route.

## Results

Run 1 (all three tests, 304.8 s): R30 and R32 passed; **R29 failed before the workflow started**: the first `bge-m3` embed call while indexing timed out at the adapter's 60 s limit (`httpcore.ReadTimeout` -> `ProviderCallError`) because Ollama was still loading the models cold (R30's first case in the same run took 164.2 s). Infrastructure warm-up, not a workflow result.

Run 2 (R29 only, models warm, `-k r29`, 13.3 s): passed.

### R29 corrective RAG (run 2)

```
R29 case=recovery_en status=abstained reason=no_relevant_evidence workflow_status=no_progress exit_reason=repeated_query decisions=['incorrect'] calls_by_role={'grader': 3, 'rewriter': 1, 'generator': 0} evidence_level=None rewrite_repeated=True grader_invalid=0 model_calls=4 ledger_calls=4 wall_s=2.4
R29 case=recovery_ar status=abstained reason=no_relevant_evidence workflow_status=no_progress exit_reason=repeated_query decisions=['incorrect'] calls_by_role={'grader': 3, 'rewriter': 1, 'generator': 0} evidence_level=None rewrite_repeated=True grader_invalid=0 model_calls=4 ledger_calls=4 wall_s=2.0
R29 case=unanswerable status=abstained reason=no_relevant_evidence workflow_status=no_progress exit_reason=repeated_query decisions=['incorrect'] calls_by_role={'grader': 5, 'rewriter': 1, 'generator': 0} evidence_level=None rewrite_repeated=True grader_invalid=0 model_calls=6 ledger_calls=6 wall_s=4.5
```

**Recovery did not happen live (0 of 2).** In both recovery cases the grader correctly rejected the distractor passages (`incorrect`), but the R13 rewriter returned the question unchanged, so the run stopped as `no_progress` / `repeated_query` and abstained without a generator call. A direct probe of the R13 rewriter with the same model (orchestrator, same day) confirmed the output was valid JSON (`status=applied`) and identical to the input for both the English and the Arabic question: the model judged the question already clear. The test wrapper returns distractors only for the exact original question, so any different rewrite would have reached the fact. This is the live losing case for R29: a rewrite-only "corrective" step cannot recover when the question is already well formed and retrieval, not wording, is the problem (CRAG's web search fallback, R44, is not built). The unanswerable case abstained correctly (6 calls).

### R30 prompt self-checks (run 1)

```
R30 case=j1_en_supported gold_supported=True judge=supported lexical=supported_lexical status=answered reason=None revision=accepted judge_invalid=0 model_calls=2 wall_s=164.2
R30 case=j2_en_supported gold_supported=True judge=supported lexical=supported_lexical status=answered reason=None revision=accepted judge_invalid=0 model_calls=2 wall_s=0.5
R30 case=j3_en_contradicted gold_supported=False judge=unsupported lexical=unsupported_lexical status=abstained reason=unsupported_claim revision=abstained judge_invalid=0 model_calls=2 wall_s=0.5
R30 case=j4_en_unsupported gold_supported=False judge=unsupported lexical=unsupported_lexical status=abstained reason=unsupported_claim revision=abstained judge_invalid=0 model_calls=2 wall_s=0.5
R30 case=j5_ar_supported gold_supported=True judge=supported lexical=supported_lexical status=answered reason=None revision=accepted judge_invalid=0 model_calls=2 wall_s=0.5
R30 case=j6_ar_contradicted gold_supported=False judge=unsupported lexical=supported_lexical status=abstained reason=unsupported_claim revision=abstained judge_invalid=0 model_calls=2 wall_s=0.5
R30 judge_confusion={'tp': 3, 'fp': 0, 'tn': 3, 'fn': 0, 'false_positive_rate': 0.0}
R30 case=mixed_two_claims status=answered reason=None claims=[{'index': 0, 'judge': 'supported', 'lexical': 'supported_lexical', 'kept': True}, {'index': 1, 'judge': 'unsupported', 'lexical': 'unsupported_lexical', 'kept': False}] revision=dropped answer='The observatory records sea levels every 17 minutes [S1].'
```

On these 6 hand-labelled single-claim cases the real judge matched every gold label (tp 3, fp 0, tn 3, fn 0). Six cases are far too few to estimate a false-positive rate; this shows the plumbing works on a real model, not judge quality. Note `j6_ar_contradicted`: the lexical check said `supported_lexical` (word overlap) while the judge said `unsupported`, which is the case the judge exists for. The two-claim answer dropped the unsupported claim and kept the supported one.

### R32 adaptive routing (run 1)

```
R32 case=en1 cohort=en acceptable=['retrieval'] route=retrieval rule=single_clause fallback=False status=answered reason=None workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=1.3
R32 case=en2 cohort=en acceptable=['advanced'] route=advanced rule=multi_clause fallback=False status=answered reason=None workflow_status=completed graph_exit_status=completed model_calls=6 wall_s=7.2
R32 case=en3 cohort=en acceptable=['direct'] route=direct rule=small_talk fallback=False status=ungrounded reason=None workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=0.6
R32 case=en4 cohort=en acceptable=['retrieval'] route=advanced rule=multi_clause fallback=False status=abstained reason=no_relevant_evidence workflow_status=no_progress graph_exit_status=completed model_calls=12 wall_s=9.9
R32 case=ar1 cohort=ar acceptable=['retrieval'] route=retrieval rule=single_clause fallback=False status=answered reason=None workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=14.5
R32 case=ar2 cohort=ar acceptable=['direct'] route=direct rule=small_talk fallback=False status=ungrounded reason=None workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=0.6
R32 case=ar3 cohort=ar acceptable=['advanced'] route=advanced rule=multi_clause fallback=False status=abstained reason=model_declined workflow_status=completed graph_exit_status=completed model_calls=6 wall_s=6.4
R32 case=ar4 cohort=ar acceptable=['retrieval'] route=retrieval rule=single_clause fallback=False status=abstained reason=model_declined workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=2.8
R32 case=mx1 cohort=mixed acceptable=['retrieval'] route=retrieval rule=single_clause fallback=False status=answered reason=None workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=3.6
R32 case=mx2 cohort=mixed acceptable=['direct'] route=direct rule=small_talk fallback=False status=ungrounded reason=None workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=0.6
R32 case=un1 cohort=unanswerable acceptable=['retrieval'] route=retrieval rule=single_clause fallback=False status=abstained reason=model_declined workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=3.2
R32 case=un2 cohort=unanswerable acceptable=['retrieval'] route=retrieval rule=single_clause fallback=False status=abstained reason=model_declined workflow_status=completed graph_exit_status=completed model_calls=1 wall_s=1.1
R32 accuracy=0.9166666666666666 correct=11/12 fallback_rate=0.0 per_cohort={'en': {'n': 4, 'correct': 3, 'accuracy': 0.75}, 'ar': {'n': 4, 'correct': 4, 'accuracy': 1.0}, 'mixed': {'n': 2, 'correct': 2, 'accuracy': 1.0}, 'unanswerable': {'n': 2, 'correct': 2, 'accuracy': 1.0}}
R32 confusion={'direct': {'direct': 3, 'retrieval': 0, 'advanced': 0}, 'retrieval': {'direct': 0, 'retrieval': 6, 'advanced': 1}, 'advanced': {'direct': 0, 'retrieval': 0, 'advanced': 2}}
R32 route=advanced cases=3 model_calls_total=24 per_case=[6, 12, 6]
R32 route=direct cases=3 model_calls_total=3 per_case=[1, 1, 1]
R32 route=retrieval cases=6 model_calls_total=6 per_case=[1, 1, 1, 1, 1, 1]
```

Route accuracy 11/12 is the rule router (no model call) and matches the offline figure; the known error `en4` went `advanced`, where R29 ran 12 model calls and ended `no_progress` (the outer graph state still shows `completed`, the known limit in the R32 lesson). Model calls per route: direct 1, retrieval 1, advanced 6-12 per case. Several answers abstained (`model_declined`) or were `ungrounded` (direct route, no retrieval by design); answer quality was not judged.

## Offline reference (deterministic, scripted models, not live)

These come from the offline test suite (scripted models):

- R32 rule router on the 12-case fixture (no model call): 11 of 12 correct, fallback 0 of 12; the one error is `en4` (a single question with "and" goes to `advanced`). Test: `tests/answering/test_routing.py::test_evaluate_router_exact_numbers_and_the_known_clause_error`.
- R29 scripted recovery: 6 model calls (grader 4, rewriter 1, generator 1); scripted no-progress: 3 calls, no generator call. Tests: `tests/answering/test_crag.py`.
- R30 scripted judge false positive: the claim "every 91 hours" against a passage that says 17 minutes is accepted when the scripted judge says "supported"; `judge_lexical_disagree` counts it. Test: `tests/answering/test_self_check.py::test_judge_false_positive_is_accepted_and_shows_as_disagreement`.
