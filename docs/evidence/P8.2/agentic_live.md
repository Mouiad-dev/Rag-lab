# P8.2 local agentic evidence: R33, R34 and R44

Status: one local run, 2026-11-28 00:03-00:05 (Windows 11, Ollama 0.40.18). `1 passed in 95.64s`. One run each, not an evaluation and not a benchmark; outcomes from a small local model can change between runs.

Command:

```bash
RAG_LIVE_OLLAMA=1 uv run pytest tests/live/test_agentic_live.py -m live -v -s -p no:cacheprovider
```

Models: local Ollama `gemma4:e4b` chat (`dc35e8d9c606`) and `bge-m3` embeddings (`790764642607`) through provider ports, both re-pulled on 2026-11-27 with the owner's OK (the Ollama model store was empty). The test warms both models before timing. No keys, no paid calls, no real web.

No real web adapter has been run live (the SearXNG adapter from P8.2-06 is owner-gated); R44 runs only with an injected WebSearch.

The test asserts structure and bounds only (budgets, statuses, the queries the fake web adapter `received`, no canary in traces). Expected model outcomes are printed as `expected=... met=...`, not asserted.

## Run history (same day)

1. 2026-11-27 22:57: failed before any workflow, `bge-m3` HTTP 404 `model_not_found` (no local models). Models re-pulled.
2. 2026-11-27 23:58: failed at the first R34 case: the test asserted `hop_count >= 1`, but the planner output was rejected (`plan_invalid`), a model outcome. The test was changed to print first and allow zero hops only with `plan_invalid`.
3. 2026-11-28 00:01: R34 and R33 printed (same outcomes as below); R44 failed with `node_error`. Cause (found with a local debug hook): the live test's own `FakeWebSearch` had no `provider_id`, which the `WebSearch` port requires. Test bug, fixed.
4. 2026-11-28 00:03: passed. Output below.

## Output (run 4, copied)

R34 multi-hop (dense retriever with small k):

```text
R34 case=en_dependent single_shot_second_fact_anchor_retrieved=False
R34 case=en_dependent hop_count=0 bridge_result=None first_anchor_cited=False second_anchor_cited=False status=abstained reason=plan_invalid exit_reason=plan_invalid workflow_status=completed calls=1 wall_s=0.7
R34 case=ar_dependent single_shot_second_fact_anchor_retrieved=True
R34 case=ar_dependent hop_count=1 bridge_result='skipped' first_anchor_cited=False second_anchor_cited=False status=abstained reason=model_declined exit_reason=None workflow_status=completed calls=2 wall_s=2.1
R34 case=bridge_absent expected=bridge_not_found met=False reason=plan_invalid exit_reason=plan_invalid status=abstained workflow_status=completed calls=1
```

R33 agentic retrieval (tools R02 dense and R03 BM25; query hashes only):

```text
R33 case=tool_choice status=answered workflow_status=completed decision_log=[{'step': 1, 'action': 'search', 'tool': 'R02', 'query_sha256': '59be28807acec39ee15f4fc49ce7a04ef9d313e3ea15916d126eeb403df161e9', 'query_is_question': True, 'constraint_loss': 0, 'searches_left': 3, 'calls_before': 0, 'usd_before': '0'}, {'hits': 4, 'new_evidence': 4, 'stale': False}, {'step': 2, 'action': 'answer', 'tool': None, 'query_sha256': None, 'query_is_question': None, 'constraint_loss': None, 'searches_left': 2, 'calls_before': 1, 'usd_before': '0'}] calls=3 wall_s=4.7
R33 case=unanswerable expected=abstained met=True status=abstained reason=no_relevant_evidence forced_stop=None workflow_status=no_progress calls=2
```

R44 web fallback (injected fake web: one relevant and one hostile snippet):

```text
R44 case=enriched_en decision={'reason': 'sent', 'sent': True, 'query_sha256': '4314190f82787c16b007c6d20cb1dff069c6ef020a000bdb8dc9d72888807c28', 'term_count': 7, 'dropped': {'stopword': 3}, 'provider_id': 'fake-web', 'result_count': 2, 'outcome': 'public_web'} grades=[['W1', 'relevant'], ['W2', 'irrelevant']] labelled_status=answered:public_web searches=1 calls=9 wall_s=7.2
R44 case=enriched_ar decision={'reason': 'sent', 'sent': True, 'query_sha256': '1636881d329c6d692cf18acf47ecfba7aac20d0351223c5cb6130083a2ffdc38', 'term_count': 5, 'dropped': {}, 'provider_id': 'fake-web', 'result_count': 2, 'outcome': 'no_relevant_web_evidence'} grades=[['W1', 'irrelevant'], ['W2', 'irrelevant']] labelled_status=abstained:no_relevant_web_evidence searches=1 calls=8 wall_s=7.6
R44 case=default_policy decision={'reason': 'disabled', 'sent': False, 'query_sha256': None, 'term_count': 0, 'dropped': {}, 'provider_id': None, 'result_count': 0, 'outcome': 'disabled'} grades=[] labelled_status=abstained:no_relevant_evidence searches=0 calls=6
```

## Reading

- R34 lost on all three live cases. English: the planner reply was rejected by the plan validator (`plan_invalid`, 1 call), so no retrieval ran. Arabic: the planner made a single hop (no bridge needed, `skipped`) and the generator declined (`model_declined`). Bridge-absent: `plan_invalid` again, so the expected `bridge_not_found` path was not reached. The single-shot baseline (small k) missed the English second fact and found the Arabic one. The cause of the rejected plans was not diagnosed (the raw planner reply is not logged, by design); it is an open item. This is the R34 live losing case.
- R33 succeeded on the answerable question: one R02 search (4 new hits), then `answer`, 3 calls. The unanswerable question abstained (`no_relevant_evidence`, `no_progress`), 2 calls. R03 BM25 was offered but not chosen.
- R44 English: corpus first (nested R29), then one search with the minimised query (7 terms, 3 stopwords dropped); the relevant snippet was graded relevant and the hostile one irrelevant; the answer is labelled `public_web`. R44 Arabic: one search, both snippets graded irrelevant, abstained `no_relevant_web_evidence`. Default policy: 0 searches, `disabled`. Every query the fake adapter received passed the bound checks (length, terms, no digits, no canary).
- Call counts include the nested R29 calls for R44. Wall times are single warm runs on one machine.
