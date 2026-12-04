# R30: prompt-based self-checks (adaptation)

R30 is **not Self-RAG**. It is a plain LLM prompt that checks claims after generation. Trained reflection-token Self-RAG is R31 (`docs/techniques/lessons/R31-self-rag.md`); the two are kept separate on purpose.

## What it is
After a cited answer exists, each claim is checked with one explicit question: "do the cited passages support this claim?" Unsupported claims are removed, or the run abstains. R30 is a `workflow` plugin (`rag_foundry_answering.self_check`) on the bounded LangGraph runner (ADR-0023).

## What we built
- Graph `draft -> check -> revise`. `draft` calls `AnswerService` (R02 path). `check` splits the answer into claims (lexical-v1 citation validation) and makes one judge call per cited claim (cap `max_claims`, default 8). The judge's system message is fixed and hashed; the claim and the passages are JSON string values.
- Every claim records the judge verdict next to the lexical-v1 status; `judge_lexical_disagree` counts disagreements. `judge_eval.judge_confusion` computes the false-positive rate on labelled cases.
- Fail closed: uncited claims, claims whose passage could not be re-found, claims over the cap, and invalid judge output all count as unsupported (`judge_invalid` counts the invalid ones).
- `revise`: all claims supported keeps the answer. Otherwise `drop_claims` (default) removes the failing sentences, or `abstain` abstains with `unsupported_claim`. If nothing cited remains, it abstains. There is no regeneration call. If the run stops before `revise` (budget, time, cancel), it abstains `self_check_incomplete`; the unverified draft is never returned.
- Checkpoints hold the draft without passage text and passage references (rank, chunk id, text hash); `check` re-runs retrieval and keeps only passages whose hash matches.

## Fidelity: adaptation
A prompt-only check, no reflection tokens, no trained critic, no retrieval decision by the model, no candidate scoring. It borrows only the idea of checking support after generation. Any claim that this reproduces Self-RAG would be wrong.

## Success example
A two-claim answer where the judge marks one claim unsupported, `drop_claims` keeps the first sentence, the response carries the warning `self_check_claims_dropped`, and the evidence flag `used` is true only for markers still cited. Offline with a scripted judge: `tests/answering/test_self_check.py`. Live (local `gemma4:e4b`, 2026-11-27): the two-claim answer dropped the unsupported claim and kept the supported one; see `docs/evidence/P8.1/workflows_live.md`.

## Losing example
A judge false positive: the answer says "every 91 hours" and the passage says 17 minutes; a judge that replies `supported` lets it through, and the workflow accepts it. It is visible only as `judge_lexical_disagree >= 1` (lexical-v1 says unsupported). Offline (scripted judge): `test_judge_false_positive_is_accepted_and_shows_as_disagreement`. Live on 6 hand-labelled single-claim cases (4 English, 2 Arabic) the real judge matched every gold label (false positives 0 of 3 gold-unsupported); six cases are far too few to estimate a rate, so the false-positive risk above still stands. In the Arabic contradicted case the lexical check said supported (word overlap) and the judge said unsupported.

## Known behaviours to remember
- After `revise`, `evidence[].used` means "still cited by a kept claim", not "passed to the generator" as in `AnswerService`.
- `_drop_spans` joins the kept sentences with one space, so paragraph and list layout is lost.
- Cost: one extra model call per cited claim; the call count is in `calls_by_role.judge`.

## Limits
The judge is the same kind of small model as the generator and is not calibrated; one prompt version; sentence-level claims only; the lexical check is a weak second opinion; no regeneration; contract v1.2 has no `unsupported_claim` abstention reason (deferred, workflow vocabulary is used).

## What validation would need
Human-labelled claim/passage pairs (English and Arabic, with contradictions, partial support and unrelated passages), judge calibration and agreement with annotators, the false-positive and false-negative rates with intervals, and an answer-level comparison against plain R02 including cost per answered question.
