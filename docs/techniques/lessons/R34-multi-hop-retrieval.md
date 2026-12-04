# R34: multi-hop retrieval (adaptation)

## Method and implementation

R34 plans ordered retrieval hops. A hop can depend on an earlier fact through a placeholder; after retrieval, a bridge call must extract a verbatim span from a named passage, and that span fills the next query. The final answer uses `AnswerService` citations covering the hop evidence. Checkpoints retain references and hashes rather than passage text, and evidence is resolved again on each hop and generation.

This adapts ReWOO, Self-Ask with search and IRCoT. Planning with placeholders resembles ReWOO; letting a found fact shape later retrieval follows Self-Ask and IRCoT. The implementation has no worker model per step or chain of thought, requires an extractive bridge span, and uses the service's exact citations rather than free-form generation. It is linked to [R15](R15-decomposition.md) retrieval planning and the R29 rewriter lesson, [R29 corrective RAG](R29-corrective-rag.md): a rewriter may return a clear question unchanged, while R34 explicitly decomposes dependent questions.

## Offline examples and evidence

The offline success case resolves the first-hop bridge and uses it in a later query, then returns a structurally valid answer with source anchors for the hop evidence. The losing case has no matching bridge span and ends as `bridge_not_found` without silently falling back to single-shot retrieval. These deterministic offline examples establish control flow, not live model behavior or answer quality. see [P8.2 live evidence](../../evidence/P8.2/agentic_live.md)

Local live run (one run, `gemma4:e4b`, [evidence](../../evidence/P8.2/agentic_live.md)): R34 lost on all three cases. The English plan and the bridge-absent plan were rejected (`plan_invalid`), and the Arabic plan had one hop and the generator declined. The cause of the rejected plans is not yet diagnosed.

## Limits

Planning, bridge extraction and generation can all fail or lose constraints. A bridge is required to appear verbatim in retrieved text, so a valid paraphrase is rejected. There is no fallback to one-shot retrieval after an invalid plan or missing bridge.

## What validation needs

Run English and Arabic dependent questions where single-shot retrieval misses the second fact; inspect hop dependencies, bridge validity, both citation anchors and constraint retention. Add labelled cases for absent bridges, invalid plans and evidence changes, then compare answer and cost behavior with a single-shot baseline.

