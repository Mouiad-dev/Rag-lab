# P8.5 Tech Scout offline dry run

Date: 2026-12-01.

This run uses **synthetic fixtures** (`tests/scout/fixtures/dry_run`) and a **scripted fake model**. It shows that the plumbing works (fetch, dedup, triage, caps, cited report). It says nothing about triage quality, dedup precision on real findings, or real source behaviour. No network, no model call, no cost.

Command (exit 0):

```bash
uv run --no-sync python -m rag_foundry_worker.scout_cli run --dry-run --fixtures tests/scout/fixtures/dry_run --store memory --model fake
```

Output summary, copied from that run:

| Item | Value |
|---|---|
| Stop code | `completed` |
| fetched | 9 |
| findings | 9 |
| duplicates skipped | 3 (two catalogue duplicates, one batch duplicate) |
| triaged | 6 |
| proposals | 6 |
| errors | 0 |
| keyword_digest | 0 |
| near_dup_done / near_dup_skipped | 0 / 1 |
| usage | 238 input tokens, 54 output tokens, $0 (scripted fake) |
| caps shown | max_fetched_items 300, max_llm_triaged_items 40, max_proposals 10, max_usd_per_run 2.0 |

Every proposal line in the report carries a source URL and a retrieval date. The hostile title fixture (Markdown and script text) is escaped in the report. The Arabic and English candidates are triaged like the others. The run used the in-memory store and wrote no files.
