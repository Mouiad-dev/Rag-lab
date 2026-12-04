# R44: explicit web fallback (adaptation)

## Method and implementation

R44 is an adaptation of CRAG's web-search action. It first runs R29; under an enabled privacy policy it builds a minimised query, calls an injected `WebSearch`, grades snippets individually and labels web-backed answers. It does not fetch pages or perform CRAG strip refinement. Ambiguous corpus evidence keeps R29's partial answer and is not mixed with web evidence.

No real web adapter has been run live (the SearXNG adapter from P8.2-06 is owner-gated); R44 runs only with an injected WebSearch. This builds on [R29](R29-corrective-rag.md); compare [R46](R46-crag-reproduction.md) for the research reproduction. See [ADR-0024](../../decisions/ADR-0024-web-fallback-privacy.md) and [P8.2-06](../../tasks/P8.2-06-real-web-search-adapter.md).

## Offline examples and evidence

The offline success case enables the policy, provides a relevant injected result and checks that the web result carries its labelled status and source structure. The losing case includes a hostile snippet that is rejected by grading; under the default policy the same question performs zero searches. These scripted cases establish policy and trace behavior, not real-web performance. see [P8.2 live evidence](../../evidence/P8.2/agentic_live.md)

Local live run with an injected fake web adapter (one run, `gemma4:e4b`, [evidence](../../evidence/P8.2/agentic_live.md)): English sent one minimised query, graded the relevant snippet relevant and the hostile one irrelevant, and answered labelled `public_web`; Arabic graded both snippets irrelevant and abstained; the default policy made 0 searches.

## Limits

- The deterministic minimiser drops digits, IDs and private terms, which costs usability; confidential names that are not listed in its private-term set still leak when web is enabled.
- Freshness is surfaced, not resolved, and no snapshots are kept.
- A crash in the `web` node re-runs the search; search cost is outside `RunBudget`.
- Question text stays in checkpoints, the P8.1 trade-off.

## What validation needs

The owner must run the real adapter live. Validate privacy minimisation against sensitive names, digits and identifiers; measure relevance grading and hostile-result rejection with labelled results; exercise freshness conflicts, checkpoint recovery and search-cost accounting; and test a saved snapshot path before claiming repeatability.

Real adapter (P8.6, 2026-12-04): one run with local `gemma4:e4b` and a real SearXNG: 3 of 3 cases (EN, AR, canary) sent 1 minimised query and answered labelled `public_web`; answers not graded ([evidence](../../evidence/P8.2/web_search_live.md)).
