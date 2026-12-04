# P8.2 live web search: SearXNG adapter (R44)

Status: **run once on 2026-12-04** (owner OK "run all" on 2026-12-04). Result: 1 passed in 2.20 s.

Setup: Docker Desktop engine 29.8.2; the compose `web` profile pulled the pinned image
`searxng/searxng:2026.11.26-b5605b8f2@sha256:462d8dbeadd7c7c304be08d47084f5caba70f47a9145a01fd25990a7944e61b7`
(first pull, with the owner's OK); `SEARXNG_SECRET` was a random value in the shell only (not written anywhere);
SearXNG listens on 127.0.0.1:8888 only. Code at `d1aff82`.

```bash
export SEARXNG_SECRET=<random, shell only>
docker compose --profile web up -d searxng
RAG_SEARXNG_URL=http://127.0.0.1:8888 RAG_LIVE_WEB=1 uv run pytest tests/live/test_web_search_live.py -m live -v -s -p no:cacheprovider
docker compose --profile web rm -sf searxng
```

Printed decision (the query itself is not logged, only its hash):

```
{"reason":"sent","sent":true,"query_sha256":"4c37d42c...","term_count":4,"dropped":{"stopword":5},
 "provider_id":"searxng","result_count":3}
source_hostnames=['www.un.org', 'www.unodc.org']
```

What this shows: the minimised query (4 terms, 5 stopwords dropped) went to the real SearXNG adapter and 3 results came
back from public hosts. It is an adapter check only: no model call, no answer, no grading. R44 with a model and the real
web adapter together has not been run (the 2026-11-28 R44 model run used an injected fake web, see `agentic_live.md`).

## 2026-12-04 re-run (P8.6): R44 with a model and the real SearXNG adapter (n=1, not an evaluation)

Local Ollama (`gemma4:e4b`, `bge-m3`) plus SearXNG from `docker compose --profile web` (random `SEARXNG_SECRET` in the
shell only; queries went to public engines; container removed afterwards with `docker compose --profile web rm -sf searxng`).

```bash
RAG_LIVE_OLLAMA=1 RAG_LIVE_WEB=1 RAG_SEARXNG_URL=http://127.0.0.1:8888 \
  uv run pytest tests/live/test_web_fallback_live.py tests/live/test_web_search_live.py -m live -v -s -p no:cacheprovider
```

Result: `2 passed in 48.02s`. R44 end to end (`test_r44_web_fallback_real_searxng_live`), per case (query hash only is logged):

| Case | status | reason | searches | decision | result_count | hostnames |
|---|---|---|---|---|---|---|
| public_en | answered | public_web | 1 | sent, 5 terms, dropped stopword 2 | 3 | en.wikipedia.org, www.loc.gov |
| public_ar | answered | public_web | 1 | sent, 4 terms, dropped stopword 1 | 3 | archive.org, foulabook.com, www.goodreads.com |
| canary_in_question | answered | public_web | 1 | sent, 5 terms, dropped private_term 1, stopword 2 | 3 | en.wikipedia.org, www.loc.gov |

The canary case sent the same query hash as `public_en` (the private term was dropped before sending). Adapter-only
test `test_r44_enriched_web_search_live`: sent, 4 terms, stopword 5 dropped, 3 results, hostnames ['www.un.org'].
Answers were not graded; "answered" is a status. n=1, not an evaluation. This closes "R44 with a model and the real web
adapter not run".
