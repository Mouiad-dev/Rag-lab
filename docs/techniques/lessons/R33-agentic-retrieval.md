# R33: agentic retrieval (adaptation)

## Method and implementation

R33 lets a model choose among a fixed allowlist of corpus retrieval tools, with a bounded sequence of search, answer and abstain actions. We built the workflow on the bounded graph runner. It records tool decisions, stop reasons and budget use; checkpoints retain chunk references and hashes, while passage text is re-retrieved when needed. Its adaptation of ReAct uses one constrained JSON action per step, stores no free-form reasoning, limits tools to configured corpus retrievers, and delegates final answering and exact citations to `AnswerService`.

Web is not an R33 tool. An agent-written query can carry passage text past the R44 privacy minimiser, which only guards queries R44 constructs itself. Web as an R33 tool is planned with R35 in P8.3.

## Offline examples and evidence

The offline success case follows a selected corpus tool and completes with bounded decision and citation traces. The losing case has no useful corpus evidence and terminates by abstaining with `no_progress` or the configured `search_cap` stop. These scripted offline cases establish the workflow shape, not retrieval or answer quality. see [P8.2 live evidence](../../evidence/P8.2/agentic_live.md)

Local live run (one run, `gemma4:e4b`, [evidence](../../evidence/P8.2/agentic_live.md)): the answerable question used one R02 search and answered in 3 calls; the unanswerable question abstained (`no_progress`) in 2 calls. R03 was offered but not chosen.

## Limits

A model can select a poor tool or query; a bounded trace does not establish that a search was useful. The tool set contains corpus retrievers only, and answer quality is not measured here. Notes contain query text, so trace consumers must treat them as potentially sensitive.

## What validation needs

Run the local live cases, then evaluate labelled answerable and unanswerable questions against a single-shot baseline. Review tool choice, recovery, abstention, citations and cost separately, including privacy review before adding web or other external tools.

