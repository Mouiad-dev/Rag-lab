# R29: corrective RAG (adaptation)

## What it is
Corrective RAG grades what retrieval returned, and when the evidence is weak it rewrites the query and retries instead of answering from bad context. R29 is a `workflow` plugin (`rag_foundry_answering.crag`) that runs on the bounded LangGraph runner (ADR-0023).

## What we built
- Graph `retrieve -> grade -> decide -> (rewrite -> retrieve) | generate`. One grader call per retrieved passage (top k, default 5) returns `relevant`, `partial` or `irrelevant`. The passage is a JSON string value; the system prompt is fixed and hashed (`grader_prompt_sha256`).
- Decision: any `relevant` gives `correct` and answers with the relevant passages. All `irrelevant` gives `incorrect`; a mix with only `partial` gives `ambiguous`. Both rewrite (R13 rewriter) and re-retrieve from the corpus, within the round and call caps. When a cap is reached, kept passages (partial ones are labelled `evidence_level: partial`) are answered, and with nothing kept the run abstains.
- Bounds: `max_rounds`, model calls, steps, wall time and USD are hard caps. A rewrite equal to an already visited query ends the run as `no_progress` (`repeated_query`); a round with no new evidence ends it as `no_progress` (`no_new_evidence`). With nothing kept the answer is an abstention `no_relevant_evidence`; the answer service is never called on empty evidence.
- Invalid grader output counts as `irrelevant` (fail closed) and is counted in `grader_invalid`.
- Checkpoints hold references (chunk id, text hash) and labels, never passage text. A resume re-retrieves and drops passages whose hash changed (`evidence_changed`).

## Fidelity: adaptation
Follows the idea of Yan et al. 2024, "Corrective Retrieval Augmented Generation" (CRAG). Not reproduced: no trained T5 retrieval evaluator (an LLM prompt grades instead), no decompose-then-recompose knowledge strips, and the web search fallback is not built (R44 stays planned; "incorrect" here means rewrite and re-retrieve from the corpus, then abstain). The labels and thresholds are ours.

## Success example
The first retrieval returns only distractors; all graded `irrelevant`; the rewriter produces a new query; the second retrieval finds the fact, graded `relevant`; one generator call answers with the cited fact. Offline (scripted models): decisions `incorrect, correct`, 6 model calls (grader 4, rewriter 1, generator 1), the citation resolves to the fact span (`tests/answering/test_crag.py`). Live (local `gemma4:e4b`, 2026-11-27): recovery did **not** happen (0 of 2, see the losing example); see `docs/evidence/P8.1/workflows_live.md`.

## Losing example
Nothing relevant exists for the question, or the rewrite repeats the question: the run stops as `no_progress` after 3 model calls, no generator call, and the answer is an abstention `no_relevant_evidence`. The method costs calls even when it cannot help: one grader call per passage per round. Offline numbers are scripted. Live (local `gemma4:e4b`, 2026-11-27) this is what happened in both recovery cases: the grader correctly rejected the distractors (`incorrect`), but the R13 rewriter returned the question unchanged (valid output, the model judged the question already clear), so the run stopped `no_progress` / `repeated_query` after 4 calls and abstained. A rewrite-only corrective step cannot help when the wording is fine and retrieval is the problem; CRAG's web fallback (R44) is not built. Evidence: `docs/evidence/P8.1/workflows_live.md`.

## Known behaviours to remember
- Returned anchors carry no quote text (checkpoints hold no passage text). A consumer resolves quotes by `anchor_id`; resolving the stripped anchor object directly gives `unsupported_precision`.
- On a repeated-evidence round already-graded refs are graded again: extra calls, bounded by `max_rounds` and the call budget.
- Status vocabulary is the workflow one (`completed`, `no_progress`, `budget_exhausted`); contract v1.2 abstention reasons stay deferred.

## Limits
LLM grader quality is unmeasured and a grader can be wrong in both directions; there is no web fallback; no calibration; local small model only; one query language per run. A better rewrite is not guaranteed: R13 can lose constraints (see R13). The paper-faithful reproduction is R46 (CRAG research reproduction, blocked; see `docs/techniques/lessons/R46-crag-reproduction.md` and ADR-0022); this entry is not a substitute for it.

## What validation would need
A labelled question set with known answerable and unanswerable cases (Arabic and English), grader accuracy against human labels, recovery rate and extra cost against plain R02 on the same set, and a no-regression check on questions R02 already answers.
