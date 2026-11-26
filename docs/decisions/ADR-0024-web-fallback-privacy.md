# ADR-0024: Web fallback privacy gate (R44)

Date: 2026-11-27
Status: Accepted (owner, 2026-11-27)

## Context
P8.2 adds a web fallback (R44) for questions the corpus cannot answer. A web search sends text to a third party, so it needs one gate, a minimal query and an honest account of what still leaks.

## Decision
- The gate is off by default. Only `enriched` mode with `web_fallback` true may call out; `source_only` never does. The port `WebSearch` lives in `packages/providers`; vendor code stays in adapters.
- Only the minimised question words leave the process. Passage text never does. The query is built from the user's question, never from retrieved passages. Removed before sending: private terms (multi-word, Arabic clitics and `ال` handled), e-mails, URLs, numbers, identifiers and stopwords.
- Residual risk: enabling `enriched` sends the question's remaining words, so any confidential name that is not in `private_terms` leaks. Only `private_terms` protects letter-only names, codes and bare domains (e.g. corp.internal, bob@corp); AB-12 sends AB.
- Digits are dropped except 4-digit years (1900-2099). The cost: versions, model numbers and amounts are lost.
- The SHA-256 of a short query is not anonymous: it can be guessed by trying dictionary words. Hashes are for correlation, not privacy.
- One search per run, plus one more if a crash inside the R44 `web` node forces a re-run. The adapter makes a single attempt, with no web retry in v1 (ADR-0001 and P2.5: retries live only in wrappers). Search cost is outside `RunBudget`.
- Web results are untrusted data. Web evidence is labelled `public_web` and never merged into a corpus `RunResponse`.
- Traces hold hashes and counts. The checkpointed final output may hold the result URL, title and dates (public metadata), never the snippet or page text. The ADR-0023 "no URLs in state" rule means service endpoints.
- No page snapshots are kept (partial-source state).
- Known trade-off kept from P8.1: `WorkflowState.question` and derived query texts stay in scoped checkpoints.

## Consequences
- Every gate decision (`disabled`, `source_only`, `no_adapter`, `query_too_private`, `sent`, `error`) is recorded with hashes and counts, never query text.
- A question with too few remaining terms is blocked (`query_too_private`) instead of sent.
