# RAG Foundry course notes: Phase 5 (retrieval) and Phase 6 (evaluation, context, judges)

These notes are both a handbook chapter and the source for a narrated video. Every claim points at real code
in this repository. Line ranges were checked against the working tree on 2026-12-08. When something is
offline-only, scripted, or not measured, the notes say so.

Status in `docs/PROGRESS.md` (rows 44-45 and 75-84):

- Phase 5 is **done**. P5.1 to P5.5 are done.
- Phase 6 is **in progress**. P6.1 to P6.4 are done. P6.5 is in progress: the judge tooling and one live
  judge run exist, but judge-human agreement is **not yet measured** because there are **0 human labels**.

Three honesty rules run through the whole chapter:

1. Most evidence files use tiny fixtures, scripted chat models, or a test-only "lexical embedder" (a hashed
   bag of words with 256 buckets). They show plumbing. They are **not benchmarks**.
2. Live runs exist for some techniques (R05, R12, R13-R18, R19, R20, R28, R42, the judge). Each is one
   local run, usually with Ollama `gemma4:e4b`. One run is a smoke test, not an evaluation.
3. The project never calls PostgreSQL full-text search "BM25". R03 is BM25. R04 is PostgreSQL FTS with
   `ts_rank_cd`. They are separate techniques with separate scores.

---

## Part 1. Shared ideas you need first

### 1.1 The result object

Every retriever returns a `RetrievalResult`. It holds `technique_id`, `grounding` ("corpus" or "none"),
`index_version_id`, `hits`, and a `scoring` string. Each hit is a `RetrievedChunk` with:

- `chunk_id`, `extraction_view_id`, `start`, `end`: the exact source span (code-point offsets).
- `block_ids`: the source blocks the span touches.
- `text`: the chunk text, copied from the source.
- `score`, `rank` (1, 2, 3 ... with no gaps), `distance` (only for vector search).
- `score_components`: a list of named numbers that explain the score.
- `parent_start`, `parent_end`: the parent span, when the chunker (C18) stored one.

The `score_components` list is the heart of "inspectability". BM25 stores one `bm25_term` per query term.
RRF stores one `rrf_contribution` per branch. A reranker adds `input_rank` and `rerank_score`. Each later
stage **appends** to the list. So at the end you can read the whole history of a candidate.

### 1.2 Guard rails that every stage repeats

- **Scope.** Every index call takes the authenticated `Scope` (tenant and project). The SQL always filters
  by `tenant_id`, `project_id` and `index_version_id`.
- **Ready state.** A retriever refuses an index version that is not `ready` (`not_ready`).
- **Input size.** Questions longer than 2000 characters fail with `query_too_long`; empty ones fail with
  `empty_query`.
- **No new candidates.** Selection stages (dedup, MMR, filters, rerankers) may drop or reorder hits.
  They may never add a chunk. Rerankers check this explicitly (`rerank_added_candidate`).
- **Same version.** Fusion refuses to mix results from different index versions (`fusion_version_mismatch`).

### 1.3 Plugins and the catalogue

Each technique is a plugin class with a `manifest` (technique ID, kind, version, fidelity, config model).
Fidelity is `FAITHFUL` when the code follows the published method closely, and `ADAPTATION` when it
changes something on purpose. The catalogue `config/techniques.json` marks R03 to R28 and R42 as
`implemented`, with `production_eligible: false` for all of them.

---

## Part 2. Phase 5: retrieval

### 2.1 Goal

Give the lab a full first-stage retrieval toolbox. Each tool must:

- show **why** a chunk ranked where it did (score components),
- keep **provenance** (exact source spans),
- never **widen** the user's authorized scope,
- **meter** every extra model call,
- make rank changes **visible** (inspection).

Roadmap rows (`docs/plan/ROADMAP.md` lines 61-65): P5.1 lexical, P5.2 hybrid and fusion, P5.3 selection
and filters, P5.4 query transforms, P5.5 reranking and inspection.

### 2.2 Flow

1. The user asks a question inside an authenticated scope.
2. Optional **query transform** (R13-R18, R12) turns the question into one or more retrieval queries.
   The original question is always kept in the trace.
3. **First-stage retrieval** runs one or more branches: R02 dense (Phase 4), R03 BM25, R04 FTS, R05
   learned sparse.
4. **Fusion** (R07 RRF or R08 weighted) merges branches. R06 hybrid packages "lexical + dense + fusion".
5. **Filters** (R11) keep only hits from allowed documents.
6. **Selection** (R10 dedup, R09 MMR) removes repeats and adds diversity.
7. **Reranking** (R19 cross-encoder, R20 LLM listwise) reorders a bounded candidate list.
8. **Inspection** records each stage and the rank changes between stages.

```mermaid
flowchart TD
    Q[User question + Scope] --> T{Query transform?}
    T -->|R12 self-query| F0[Metadata filter]
    T -->|R13-R18| QS[Retrieval queries<br/>original kept]
    T -->|none| QS
    QS --> B1[R02 dense]
    QS --> B2[R03 BM25]
    QS --> B3[R04 PostgreSQL FTS]
    QS --> B4[R05 learned sparse]
    B1 & B2 & B3 & B4 --> FU[R07 RRF / R08 weighted<br/>R06 hybrid wraps this]
    F0 --> R11[R11 metadata filter<br/>post-filter, never widens]
    FU --> R11
    R11 --> SEL[R10 dedup / R09 MMR]
    SEL --> RR[R19 cross-encoder / R20 LLM rerank<br/>cannot add candidates]
    RR --> INS[Inspection: stages + rank changes]
```

---

### 2.3 R03: BM25 (Okapi BM25, in process)

**Problem.** Dense vectors are bad at exact strings: part numbers like `AB-1234`, rare names, codes.
A word-matching score handles them well.

**Algorithm and math.** For a query with distinct terms q1..qn and a chunk D:

```
score(D, Q) = sum over query terms t present in D of
              IDF(t) * tf(t, D) * (k1 + 1)
              / ( tf(t, D) + k1 * (1 - b + b * |D| / avgdl) )

IDF(t) = ln( 1 + (N - df(t) + 0.5) / (df(t) + 0.5) )
```

- `tf(t, D)`: how many times t appears in D.
- `|D|`: number of tokens in D. `avgdl`: average token count over the corpus.
- `N`: number of chunks. `df(t)`: number of chunks that contain t.
- `k1` controls term-frequency saturation. More repeats help less and less.
- `b` controls length normalization. `b = 0` ignores length; `b = 1` normalizes fully.
- The `1 + ...` inside the log is the Lucene-style IDF. It never goes negative, even for very common terms.

**What our code does.**

- Config: `k=5`, `k1=1.2`, `b=0.75`, `max_chunks=20000` (`bm25.py:24-30`).
- It pages through all chunks of the index version (500 per page), tokenizes each, and builds term
  frequencies, document frequencies and lengths (`bm25.py:53-77`). Stats are cached per retriever object.
  Over `max_chunks` it fails with `lexical_corpus_too_large`. It does not silently cut.
- Query terms are deduplicated in order (`bm25.py:84`). Each distinct term counts once.
- It re-reads the index version state on every call, even with cached stats (`bm25.py:88-90`).
- IDF and the per-term value (`bm25.py:94-110`):

```python
idfs = {
    term: log(1.0 + (count - document_freq[term] + 0.5) / (document_freq[term] + 0.5)) for term in query_terms
}
...
denominator = (
    tf + self.config.k1 * (1.0 - self.config.b + self.config.b * length / average_length)
    if average_length
    else float(tf)
)
value = idf * tf * (self.config.k1 + 1.0) / denominator
components.append(ScoreComponent(name="bm25_term", term=term, value=value))
```

- Only chunks with score > 0 are kept. Sort is by score descending, then chunk ordinal (`bm25.py:115`).
  The `scoring` label is `bm25-okapi-lucene-idf`.

**The tokenizer** (`lexical_text.py:13-30`, ID `lab-lexical-v1`). It is Arabic-aware:

- normalizes text (removes bidi controls, tatweel and harakat, folds alef variants),
- folds Arabic-Indic and Persian digits to ASCII,
- casefolds,
- emits word tokens, and **also** whole identifiers that contain a digit, such as `ab-1234`.

It does **not** stem, remove stopwords, or split clitics. So `مكتبة` does not match `المكتبة`.

**Worked example (from `tests/indexing/test_bm25.py:59-65`).** Corpus: `"alpha beta"`, `"alpha"`,
`"gamma"`. Query: `beta`.

- N = 3, df(beta) = 1. IDF = ln(1 + 2.5/1.5) = ln(2.667) = 0.9808.
- Lengths 2, 1, 1. avgdl = 4/3. For chunk 0: tf = 1, |D| = 2.
- Denominator = 1 + 1.2 × (0.25 + 0.75 × 2 / 1.333) = 1 + 1.2 × 1.375 = 2.65.
- Score = 0.9808 × 1 × 2.2 / 2.65 = **0.8143**. The test asserts 0.814273.
- Only chunk 0 contains `beta`, so there is one hit.

A real fixture run (`docs/evidence/P5.1/lexical_observations.md`): query `AB-1234` gave score 8.4872 with
three components: `ab` 3.4316, `1234` 2.5278, `ab-1234` 2.5278. The whole-identifier token is visible.

**What is stored.** Nothing new in the database. BM25 statistics live in memory per retriever.
The result carries per-term components.

**Tests.** `tests/indexing/test_bm25.py`: formula and components sum to the score (59), parent offsets
kept (68), identifier is a whole token (78), Arabic normalization (96), no stemming or clitic split (101),
over-size corpus fails (137), other scopes see nothing (163), cached stats still recheck readiness (175).
The runner test `tests/evaluation/test_runner.py:215` checks an exact identifier case gets RR = 1.

**When it loses.** Paraphrases with no shared words. Arabic clitics (`ال`, `و`, `ب`) because there is no
stemming. Very large corpora: it is in process and capped at 20,000 chunks.

**Open items.** No stemming or Arabic light stemmer. Stats are rebuilt per retriever object; there is no
persisted BM25 index.

---

### 2.4 R04: PostgreSQL full-text search (not BM25)

**Problem.** We also want the database's own lexical search, as a separate baseline. It uses an index,
so it scales better than in-process BM25. But it scores differently, and we must not pretend otherwise.

**Algorithm.**

1. At write time, a generated column stores `to_tsvector('simple', text)` and a GIN index covers it
   (migration `0008_chunks_fts_simple.py`, lines 12-16).
2. At query time, `websearch_to_tsquery('simple', :q)` parses the query. In `and` mode the user text goes
   straight in. In `or` mode the code first extracts words and joins them with ` or `.
3. `c.fts_simple @@ q` keeps matching chunks.
4. `ts_rank_cd(c.fts_simple, q, 0)` scores them. Ties break by chunk ordinal.

**The `ts_rank_cd` math (cover density).** This is a summary of how PostgreSQL computes it; check it
against the docs of your PostgreSQL version before teaching exact numbers.

- A **cover** is a shortest stretch of the document that contains the matched query items.
- Each cover adds `Cpos / (1 + noise)`. `Cpos` is the cover's item count divided by the sum of
  inverse lexeme weights. With no `setweight`, every lexeme has class D weight 0.1, so `Cpos = 0.1`.
  `noise` grows with the number of non-query positions inside the cover.
- The score is the sum over covers. Normalization flag `0` means **no length normalization**.

So with plain `to_tsvector`, each tight cover is worth 0.1. That matches the real run: `AB-1234` in `and`
mode scored exactly 0.1 (one cover of `ab` and `-1234`). The OR query about the observatory scored 0.6.

**What our code does.**

- Config: `k=5`, `operator="and"`, `text_search_config="simple"` (`fts.py:19-24`). Only `simple` is allowed.
- SQL (`packages/storage/src/rag_foundry_storage/sql/index_repository.py:1271-1279`):

```sql
SELECT c.*, ts_rank_cd(c.fts_simple, q, 0) AS ts_rank
FROM chunks c JOIN index_versions v ON v.id=c.index_version_id AND v.tenant_id=c.tenant_id AND v.project_id=c.project_id,
     websearch_to_tsquery('simple', :q) q
WHERE c.fts_simple @@ q AND c.tenant_id=:t AND c.project_id=:p
  AND c.index_version_id=:i AND v.state='ready'
ORDER BY ts_rank DESC, c.ordinal LIMIT :k
```

- Each hit gets one component named `ts_rank_cd` (`fts.py:72`). The scoring label is
  `pg-fts-simple-ts_rank_cd`. The module docstring (`fts.py:1-6`) says in plain words: not BM25.

**What `simple` does to Arabic and identifiers** (real probe in the evidence file):

- Diacritics and tatweel stay inside the lexeme. `كِتَـاب` and `كتاب` are different lexemes.
- Alef forms are not folded. Arabic-Indic digits stay as they are.
- `AB-1234` becomes `ab` plus the signed number `-1234`. It does not match `AB 1234` (which gives `1234`).

**Worked example.** Diacritized query `المَخْزَن` against text containing `المخزن`: R04 returns nothing in
`and` and `or` mode. R03 finds it, because `lab-lexical-v1` removes harakat first.

**What is stored.** The generated `fts_simple tsvector` column and the `ix_chunks_fts_simple` GIN index.

**Tests.** `tests/indexing/test_fts.py` (config and registry, score mapping and parent spans, empty query
makes no index call, the in-memory index has no fake FTS). `tests/indexing/test_fts_db.py:30` needs a real
PostgreSQL (`-m db`) and compares R03 and R04 on the same index.

**When it loses.** Arabic with diacritics, alef variants, clitics. Identifier variants. `and` mode on long
natural questions often returns nothing. Scores are not comparable across queries.

**Open items.** No Arabic text-search configuration. No `setweight` per field. No length normalization.

---

### 2.5 R05: learned sparse retrieval

**Problem.** BM25 only matches surface words. A learned sparse model gives each document a weighted bag of
vocabulary terms, including some expansion terms that are not in the text. It keeps the speed and
inspectability of an inverted index but adds some semantics.

**Algorithm and math.**

- Document side: a model encodes each chunk into a sparse vector `{term: weight}`.
- Query side: here, the query is encoded by **tokenizer and lookup table only**, with no transformer pass
  (`sentence_transformers_sparse.py:1`, `sparse.py:61`). That is the "inference-free" query mode of the
  model family.
- Score = dot product over shared terms: `score(D, Q) = sum over t in Q ∩ D of w_Q(t) * w_D(t)`.

**What our code does.**

- Model: `opensearch-neural-sparse-encoding-multilingual-v1`, loaded from approved **local files only**
  (`local_files_only=True`, CPU) (`sentence_transformers_sparse.py:19-43`). If the `[sparse]` extra or the
  model folder is missing, the technique raises `TechniqueUnavailableError`. It fails loudly.
- An `encoder_key` is the SHA-256 of `[provider, model]` (`sparse.py:18-21`). Vectors built with one model
  are never mixed with another.
- `SparseIndexService.build` pages chunks (500 per page), encodes them as `document`, and stores
  `(terms, weights)` per chunk (`sparse.py:28-52`). It checks the vector count equals the chunk count.
- `LearnedSparseRetriever.retrieve` encodes the query and calls `sparse_search` (`sparse.py:88-131`).
- The SQL (`index_repository.py:167-170`) unnests stored terms, joins the query terms, and sums
  `v.weight * q.weight`. It also returns the **top 8 matched terms** per chunk. Those become
  `sparse_term` score components (`sparse.py:119`). Scoring label: `learned-sparse-dot`.

**Worked example (real, local model, `docs/evidence/P5.1/learned_sparse_observations.md`).** Query "Where
was the basalt sample collected?" ranked doc 0 first with 15.519. Top contributions:
`basal: 3.394 × 1.825`, `sample: 3.105 × 1.160`, `collected: 2.612 × 0.908`. You can see each product.
The paraphrase "Which volcanic rock was gathered close to the icy north?" still ranked doc 0 first (6.514)
through `volcanic`, `rock`, `north`: terms the document vector added beyond its text.

**What is stored.** Table `chunk_sparse_vectors` (migration `0009`): scope columns, `chunk_id`,
`encoder_key`, `terms text[]`, `weights real[]`, with a check that both arrays have the same length.

**Tests.** `tests/indexing/test_sparse.py` (vector validation, unavailable when model or package is
missing, build paginates and retriever scores terms, count mismatch fails, writes use a unit of work),
`tests/indexing/test_sparse_db.py` (database), `tests/live/test_sparse_live.py` (local model).

**When it loses.** The evidence has a "shared words, wrong fact" query (copper vs basalt): a dot product
cannot see that the fact is wrong. Negation is ignored. Vectors can be large (the demo estimates 1-4 KB
per document versus 4 KB for a 1024-dim float vector).

**Open items.** Eight documents only; no quality or speed claim. Memory numbers are estimates, not
measured database size.

---

### 2.6 R07: reciprocal rank fusion (RRF)

**Problem.** BM25 scores (like 8.49) and cosine similarities (like 0.83) live on different scales. You
cannot add them. RRF ignores raw scores and only uses ranks.

**Math.** For a chunk d and branches i:

```
RRF(d) = sum over branches i that returned d of  1 / (k_rrf + rank_i(d))
```

`k_rrf = 60` by default. A larger `k_rrf` flattens the difference between rank 1 and rank 10.

**What our code does.**

- `check_inputs` (`fusion.py:22-48`) refuses: fewer than 2 branches, two branches with the same technique
  ID, non-corpus results, mixed index versions, ranks that are not 1..n, the same chunk twice in one branch,
  and the same chunk ID with different span or text in two branches (`fusion_candidate_conflict`).
- `RrfFusion.fuse` (`fusion.py:80-96`) sums `rrf_contribution(rank, rrf_k) = 1 / (rrf_k + rank)`
  (`fusion.py:99-100`). For each branch it appends the branch's own components (tagged with `source` and
  `source_rank`) and one `rrf_contribution` component.
- Final order uses `fusion_sort_key` (`fusion.py:165-166`): score rounded to 12 decimals (descending), then
  best rank, then extraction view, start, end, and finally chunk ID. This was made stable in P5.5-01 so
  that two builds of the same index give the same order even when chunk UUIDs differ.

```python
def fusion_sort_key(score: float, best_rank: int, hit: RetrievedChunk, chunk_id: str) -> tuple:
    return (-round(score, 12), best_rank, hit.extraction_view_id, hit.start, hit.end, chunk_id)
```

**Worked example (`tests/indexing/test_fusion.py:28-43`).** BM25 list: x, y, z. Dense list: y, w.

- y = 1/62 + 1/61 = 0.03252
- x = 1/61 = 0.01639, w = 1/62 = 0.01613, z = 1/63 = 0.01587
- Order: **y, x, w, z**. y has two `rrf_contribution` components: (R03, rank 2) and (R02, rank 1).

**What is stored.** Nothing persistent. The fused hit keeps every branch component.

**Tests.** `test_fusion.py`: formula and provenance (28), tie rules (46), tie order stable across builds
(53), every error code (201), registry config validation (208). The test helper checks that the
`rrf_contribution` components sum exactly to the score.

**When it loses.** When one branch is far better, RRF still gives the weaker branch an equal vote. It
throws away score gaps: a BM25 winner that is 10 times stronger than number 2 still counts as "rank 1".

**Open items.** `k_rrf` is not tuned on data; 60 is the common default.

---

### 2.7 R08: weighted score fusion

**Problem.** Sometimes you want score gaps to matter, and you want to weight one branch more.

**Math.** For each branch i, min-max normalize its scores, then add with weights:

```
norm_i(d) = (s_i(d) - min_i) / (max_i - min_i)        (1.0 if the list has <= 1 hit or max = min)
score(d)  = sum over branches i of  w_i * norm_i(d)
```

A chunk missing from a branch gets nothing from that branch.

**What our code does** (`fusion.py:115-148`).

- `weights` empty means `1/n` per branch. If given, the keys must match the branch IDs exactly
  (`fusion_weights_mismatch`). Weights must be finite, non-negative, with a positive sum (`fusion.py:62-69`).
  Weights are used **as given**; they are not renormalized.
- Degenerate lists get norm 1.0 and an extra component `normalization_degenerate`.
- Components per branch: the branch's own components, `min_max_score`, `weighted_contribution`.
- Scoring label `weighted-minmax`. Fidelity is `ADAPTATION`.

**Worked example (`test_fusion.py:99-107`).** BM25: x=8, y=4, z=2. Dense: y=0.9, w=0.5. Equal weights 0.5.

- BM25 norms: x=1, y=1/3, z=0. Dense norms: y=1, w=0.
- y = 0.5 × 1/3 + 0.5 × 1 = **0.667**; x = 0.5; w = 0; z = 0.
- w and z tie at 0. Best rank breaks the tie: w was rank 2, z was rank 3. Order: **y, x, w, z**.
- With weights `{R03: 2, R02: 1}` (`test_fusion.py:117`): x = 2.0 and y = 2/3 + 1 = 1.667.

**Paired comparison (P5.2).** `packages/indexing/src/rag_foundry_indexing/paired.py` sweeps the lexical
weight 0.0 to 1.0 in steps of 0.1 on the **dev split only** (`paired.py:72-84`), picks the best dev MRR,
and breaks ties toward 0.5 (`choose_weight`, `paired.py:68-69`). Then it reports dev and validation.
The real report (`docs/evidence/P5.2/paired_vs_dense.md`) says the dev sweep was flat (every weight gave
MRR 1.0), so `wl=0.5` was **chosen by tie-break, not learned**. n=5 validation cases. No significance claim.

**When it loses.** Min-max is fragile: one outlier stretches the range and squashes everyone else. The
bottom hit of each branch always gets 0, even if it was good.

**Open items.** No calibration beyond min-max. The paired comparison used a test-only lexical embedder,
so it compares lexical variants, not true semantic recall.

---

### 2.8 R06: hybrid retrieval

**Problem.** Dense search finds paraphrases. Lexical search finds exact strings. Together they cover more.

**Algorithm.**

1. Run a lexical branch: R03 BM25 (default) or R04 FTS (default `or` mode inside hybrid).
2. Run the R02 dense branch.
3. Each branch returns `branch_k` candidates (default 20).
4. Fuse with R07 (default, `rrf_k=60`) or R08 (`lexical_weight=0.5`, dense gets `1 - lexical_weight`).
5. Keep the top `k` (default 5).

**Code.** `hybrid.py:19-28` (config) and `hybrid.py:73-90` (retrieve). The branches run **one after the
other**, so latency adds. The scoring label tells you everything, for example
`hybrid[R03+R02]/R07:rrf-k60` or `hybrid[R03+R02]/R08:weighted-minmax:wl=0.50`. If R04 is chosen but no
full-text index is wired, the constructor fails with `fts_unavailable`.

**Worked example.** Same as R07: lexical x, y, z and dense y, w fuse to y, x, w, z. The fused hit `y`
carries `bm25_term` components (source R03, rank 2), `cosine_similarity` (source R02, rank 1), and two
`rrf_contribution` values.

**Tests.** `tests/indexing/test_hybrid.py`: branch evidence is kept and the output only holds branch
candidates (41), weighted extremes follow one branch's order (74: weight 1.0 equals lexical order, 0.0
equals dense order), scope, readiness and lexical failures (116), registry config (178).

**When it loses.** When both branches miss, fusion cannot help. Extra latency and memory for two branches.

**Open items.** Branches are sequential, not parallel. No learned-sparse branch inside R06 yet.

---

### 2.9 R11: metadata filters

**Problem.** Users want "only this document", "only PDFs", "only things created in March". These
filters must **narrow** what the user can already see. They must never let a user see more.

**Algorithm.**

1. A `MetadataFilter` has `document_ids`, `document_version_ids` (each capped at 100), `media_types`,
   `created_from` (inclusive) and `created_to` (exclusive) (`metadata_filter.py:29-36`).
2. `intersect(a, b)` combines the configured filter with an extra filter. Lists intersect. Date bounds take
   the later start and the earlier end (`metadata_filter.py:39-54`). So the result can only shrink.
3. `resolve_views` walks the **index version's own** extraction views, loads each with the scope, and keeps
   matches (`metadata_filter.py:68-92`, `_matches` at 95-107).
4. If no views match, return an empty result **without calling the inner retriever**.
5. Otherwise run the inner retriever and drop hits from other views. Ranks are renumbered and an
   `input_rank` component is added (`metadata_filter.py:156-206`).

This is a **post-filter**. The docstring advises a large inner `k` (for example 50), or the output can
have fewer than `k` hits.

**Worked example.** Index has views V1 (PDF, 2026-03-02) and V2 (text, 2026-04-10). Filter
`media_types=[application/pdf]`. Inner retriever returns V2 chunk (rank 1), V1 chunk (rank 2). Output: one
hit, the V1 chunk, rank 1, with `input_rank = 2`. The scoring label is `filter[R02]:post:1/2views`.

**What is stored.** Nothing new. The filter is config.

**Tests.** `tests/indexing/test_metadata_filter.py`: document, media and date filters (49), a foreign
document ID short-circuits the inner retriever (99), mixed-scope filters return only the owner's subset
(118), the filter model rejects authority fields like tenant (142), intersections are subsets (153), ID
lists capped at 100 (280). This is the roadmap's required **negative test**: filters never widen scope.

**When it loses.** Post-filtering wastes work when the filter is very selective. Language and section
path are not filterable because they are not stored per chunk yet (docstring, lines 1-6).

**Open items.** Pre-filtering inside SQL; per-chunk language and section metadata.

---

### 2.10 R12: self-query filters

**Problem.** Users write filters in words: "in the 2024 report, what ...". A model can translate words into
a structured filter. But a model must never be able to name a document the user cannot see.

**Algorithm.**

1. Get the allowed choices from R11 (`choices()`), already scope-checked.
2. Replace document UUIDs with short refs `d1..dn`. The model **never sees a UUID**.
3. Send the question, the refs, names, media types and creation dates in a JSON user message. The system
   prompt (`self_query.py:21-28`) says the JSON is untrusted data.
4. Ask for exactly four keys: `document_refs`, `media_types`, `created_from`, `created_to`. Empty array or
   empty string means "not set".
5. Validate strictly (`self_query.py:128-195`):
   - truncated or non-JSON output: `invalid_model_output`;
   - unknown key: `unknown_filter_field`; missing key: `invalid_model_output`;
   - **any UUID-looking string** in any field, or a ref that was not offered: `filter_scope_widening`.
     This **always raises**, whatever `on_invalid` says (`self_query.py:115`);
   - bad media type, bad date, or start >= end: `invalid_filter_value`.
6. Map refs back to document IDs. Dates become UTC midnights. `created_to` becomes the **next** midnight
   (`_date_bound`, `self_query.py:202-208`).
7. `retrieve_with_self_query` passes the filter to R11 as `extra_filter`, which **intersects** it
   (`self_query.py:211-217`).

**Worked example.** Offered: d1 = "Annual report 2025" (PDF), d2 = "Field notes" (text). Model reply:
`{"document_refs":["d1"],"media_types":[],"created_from":"","created_to":""}`. Result: `applied`, filter
`document_ids=(<uuid of d1>)`. If the model replied `"document_refs":["3f2a...-uuid"]`, the call raises
`filter_scope_widening` and nothing is retrieved.

**What is stored.** The `SelfQueryResult` holds status, filter, usage, the prompt SHA-256 and at most 500
characters of raw model text. Usage is metered.

**Tests.** `tests/indexing/test_self_query.py`: scope widening always raises (65), a UUID in any field
widens (76), the request contains no UUIDs (86), widening skips embedding (121), invalid values and dates
(156), schema depends on model capability (171), preflight rejections make no chat call (189), Arabic sent
unescaped (265). Live: one run, `gemma4:e4b`, `applied`, 178 input / 82 output tokens, 17.1 s, cost 0.

**When it loses.** General questions: in the live run the model filled every field even for a general
question. Harmless (it only narrows), but it can hide relevant documents.

**Open items.** The system prompt tells the model "created_to is exclusive", while the code treats the
model's `created_to` date as an inclusive last day (it adds one day). Worth checking with an evaluation.

---

### 2.11 R10: evidence deduplication

**Problem.** Fusion and multi-query often return the same passage twice: copied text in two documents,
overlapping chunks, or near-identical sentences. Duplicates waste the context window.

**Algorithm.** Walk hits in rank order. Compare each hit with every **kept** hit. Apply rules in this order;
the first rule that fires wins:

1. `exact_text`: SHA-256 of NFC text is equal. Similarity 1.0. Works **across** views.
2. `span_overlap`: same view, and `overlap / min(len_a, len_b) >= span_overlap_min` (default 0.5).
3. `near_text`: Jaccard similarity of token shingles (default size 3) is at least `near_threshold`
   (default 0.8):

```
J(A, B) = |A ∩ B| / |A ∪ B|     over sets of 3-token shingles
```

   With `protect_numbers=True`, two texts whose **ordered** number tokens differ are never merged. So
   "10 kg" vs "12 kg" stay apart, and so do swapped figures.

**Code.** Config `selection.py:33-45`. Main loop `selection.py:88-159`. Rules `selection.py:162-182`.
Numbers `selection.py:192-194`. Shingles `selection.py:197-200`. Cost is at most n(n-1)/2 comparisons;
inputs are expected to be about 50 hits.

**What is recorded.** Each dropped hit becomes a `DroppedCandidate` with `kept_chunk_id`, `rule` and
`similarity`. The kept hit gets `dedup_<rule>` components. Survivors cut by `k` are listed in `truncated`.
Nothing disappears silently.

**Worked example (`tests/indexing/test_dedup.py:60-67`).** Two sentences of 13 tokens differ only in the
last word ("wall" vs "pier"). Each has 13 − 3 + 1 = 11 three-token shingles. Only the last shingle differs,
so they share 10. The union is 11 + 11 − 10 = 12. Jaccard = 10/12 = **0.833**, which is at least 0.8, so
hit b is dropped with rule `near_text` and `kept_chunk_id = a`. Neither text has a number, so number
protection does not block the merge. (Counts checked by running the lab tokenizer.)

**Tests.** Also: exact text across views keeps provenance (31), span overlap boundaries (44), conflicting
numbers protected (70), swapped numbers not merged (82), Arabic digits fold for near but not for exact
(106), survivor accounting (134).

**When it loses.** It can drop a "duplicate" that is actually a **different source** saying the same thing,
which you might want for corroboration. Near-text without number protection would merge conflicting facts.

**Open items.** No semantic (embedding) dedup rule.

---

### 2.12 R09: MMR diversity

**Problem.** The top 5 hits may all say the same thing. MMR (Carbonell and Goldstein, 1998) trades
relevance for novelty.

**Math.** Pick items one by one. At each step choose:

```
MMR(d) = λ * rel(d) - (1 - λ) * max over selected s of sim(d, s)
```

- `rel(d)` is the input score, min-max normalized over the candidate list.
- `sim` is cosine similarity of chunk embeddings (default) or cosine of lexical token counts.
- `λ = 1` is pure relevance. `λ = 0` is pure diversity.

**Code.** Config `mmr.py:19-24` (`k=5`, `lambda_mult=0.5`, `similarity="embedding"`). Relevance normalization
`mmr.py:63-65`. Greedy loop `mmr.py:69-87`. Ties break toward the earlier input rank (`-i` in the tuple).
Embedding mode reads stored vectors through `ChunkVectorReader`; a missing vector fails with
`selection_missing_vector`. Components added: `input_rank`, `mmr_relevance`, `mmr_max_similarity`,
`mmr_score` (`mmr.py:92-100`).

**Worked example (`tests/indexing/test_mmr.py:36-47`).** Texts and scores:
0 "tidal observatory sea levels" (1.0), 1 same text (0.9), 2 "chess club tuesday" (0.5),
3 "sea levels tuesday" (0.0). λ = 0.5, lexical similarity, k = 2.

- Step 1: nothing selected, max sim = 0. Chunk 0 wins: 0.5 × 1.0 = **0.5**.
- Step 2: chunk 1: 0.5 × 0.9 − 0.5 × 1.0 = −0.05. Chunk 2: 0.5 × 0.5 − 0 = **0.25**.
  Chunk 3: 0 − 0.5 × (2 / √12 = 0.577) = −0.289.
- Output: chunk 0, chunk 2. The duplicate chunk 1 is skipped.

**Tests.** Also: λ = 1 keeps input order; λ = 0 still picks chunk 0 first by tie rule; embedding mode,
missing vector, version mismatch and missing reader errors (134).

**When it loses.** The catalogue asks to "show possible loss of a relevant near-duplicate": if two chunks
are similar but **both** relevant (for example, two halves of an answer), MMR may drop one.

**Open items.** λ is not tuned on data.

---

### 2.13 Query transforms: shared machinery (R13-R18, R28)

All query transforms share `query_transform.py`:

- `GeneratedQuery` marks each query with a role (`original`, `rewrite`, `variant`, `subquestion`,
  `step_back`, `hypothetical_document`) and `synthetic: bool` (`query_transform.py:18-26`).
- `QueryTransformTrace` keeps `original_question`, all generated queries, the queries actually used,
  usage, prompt SHA-256, at most 500 chars of raw output, lost constraints and duplicates dropped
  (`query_transform.py:29-42`).
- `call_json` sends a system prompt plus a JSON user message, uses a response schema when the model
  supports structured output, and fails with `invalid_model_output` on truncation or bad JSON
  (`query_transform.py:67-86`).

**Hard-constraint check.** `_constraints` (`query_transform.py:112-134`) extracts what must not be lost:

- every token with a digit (Arabic digits folded to ASCII),
- every quoted phrase (`"..."` or `«...»`),
- negations: English `not, no, never, without, except, excluding, cannot` and any `n't` all map to `not`;
  Arabic `لا، ليس، غير، بدون، لم، لن`, also after a `و/ف/ب` prefix.

`missing_constraints(original, texts)` returns the original's constraints that appear in none of the
generated texts (`query_transform.py:141-143`). This is the "original question kept, constraints checked"
rule from the roadmap.

### 2.14 R13: question rewriting

**Problem.** Noisy or chatty questions retrieve badly. One rewrite can help.

**Algorithm.** One metered call with prompt `REWRITE_SYSTEM_V1` (`rewrite.py:22-27`) that asks to keep
numbers, identifiers, quotes and negations. Then:

- If the rewrite loses a constraint: default `on_constraint_loss="original"` → status `constraint_loss`,
  and retrieval uses the **original** question (`rewrite.py:95-110`). With `"fail"` it raises.
- Else status `applied`, retrieval uses the rewrite.
- Invalid output: default `on_invalid="fail"` raises; `"original"` returns status `rejected`.

**Worked example (from the tests).** "Which reports don't mention AB-12?" rewritten as "Which reports mention
AB-12?" loses `not` → `constraint_loss`, retrieve with the original. A rewrite "Which reports do not mention
AB-12?" keeps it, because `don't` and `do not` both map to `not` (`test_rewrite.py:83`).

**Tests.** `tests/indexing/test_rewrite.py`: metered and retrieves the rewrite (23), constraint loss (58),
negation equivalence and Arabic digits (78), invalid output (101), budget failure does not retrieve (122).

**When it loses.** A rewrite can keep every number and still change meaning (wrong entity). The guard only
covers numbers, quotes and negations.

### 2.15 R14: multi-query expansion

**Algorithm.** One call writes up to `n_variants` (default 3) variants (`multi_query.py:51-120`).
Variants equal to the question or to each other (NFC, casefold) are dropped and counted. Variants that lose
a constraint are recorded and, by default, **not** used (`drop_lossy_variants=True`). The original is
always query 0. Each query is retrieved. Then **best-rank union** (`merge_best_rank`,
`multi_query.py:129-165`): a chunk's rank is its best rank in any list; ties go to the earlier query, then
chunk ID. Score = 1 / best rank. Components `q<i>_rank_score` show where each chunk came from.

**Worked example.** q0 returns A, B. q1 returns C, A. Best ranks: A=1 (q0), C=1 (q1), B=2. Order: A (q0
beats q1 on tie), C, B.

**Tests.** `tests/indexing/test_multi_query.py`: order, metering and union components (26), duplicate,
loss and too many variants (48), NFC duplicates and invalid output usage (69), budget and registration (99).

**When it loses.** A chunk found by every query at rank 2 loses to a chunk found once at rank 1. That is
what R18 fixes. Extra cost: one chat call plus one retrieval per query.

### 2.16 R18: RAG fusion

**Algorithm.** Same variant generation as R14. Then **RRF across queries** (`rag_fusion.py:32-75`):
score = sum over queries of 1/(60 + rank), ties by `fusion_sort_key`. Components `q<i>_rrf`.

**Worked example.** q0: A, B. q1: B, C. q2: B, D. A = 1/61 = 0.0164. B = 1/62 + 1/61 + 1/61 = 0.0489.
R18 order: B, A, ... R14 order would be A or B first only by query order (A wins on tie at rank 1 with
q0). So R18 ranks "shared" hits above "one-time best" hits (`test_rag_fusion.py:19`).

**Evidence.** `docs/evidence/P5.4/query_transforms.md` has an R02 vs R14 vs R18 section with the same
scripted variants, which separates expansion benefit from fusion benefit. Scripted chat, test-only
embedder, not a benchmark.

### 2.17 R15: question decomposition

**Algorithm.** One call returns subquestions `{id, text, depends_on}` (`decompose.py:24-49`).
`_validate` (`decompose.py:67-89`) requires IDs `s1..s99`, unique, at most `max_subquestions` (default 4),
and every dependency must name an **earlier** subquestion (`invalid_dependency`, always raised). If the
subquestions together lose a constraint of the original, retrieval falls back to the original only
(`decompose.py:158`). Otherwise it retrieves the original plus every subquestion and merges by best rank.

**Worked example.** "Who founded the Port Sallow observatory and in which year was it rebuilt?" →
s1 "Who founded the Port Sallow observatory?", s2 "In which year was the Port Sallow observatory rebuilt?".
Queries: original, s1, s2.

**Note.** The dependencies are **recorded**, not executed in order. Subquestions do not see earlier answers.

**Tests.** `tests/indexing/test_decompose.py` (24, 59).

### 2.18 R16: step-back retrieval

**Algorithm.** One zero-shot call writes a more general question (`step_back.py:24-35`). If it equals the
original (NFC, casefold), it is dropped. Otherwise retrieve original + step-back and merge by best rank.
Lost constraints are **recorded** but the status stays `applied`, because generalizing is the point; the
original query still carries the exact constraints.

**Worked example.** "What was the sea level at Port Sallow on 3 March?" → "How does the Port Sallow
observatory measure sea levels?" The hard constraints of the original are just `('3',)` (month words are
not hard constraints here), so `lost_constraints = ('3',)` is recorded. Status stays `applied`, and the
original question still runs as query 0, so the date is not lost from retrieval.

**Tests.** `tests/indexing/test_step_back.py` (20, 44). **When it loses:** the general query can pull in
background text that crowds out the specific fact.

### 2.19 R17: HyDE

**Problem.** A question and its answer passage look different. Gao et al. (arXiv 2212.10496) embed a
hypothetical answer instead.

**Algorithm (`hyde.py:60-160`).**

1. Check the embedder matches the index version's `embedding_key`, else `incompatible_embedding`.
2. One call writes `n_passages` (default 1) short passages; temperature default **0.7**.
3. Embed passages as `document`. If `include_question` (default true), also embed the question as `query`.
4. L2-normalize each vector, then average:

```
v = (1/m) * sum_j  e_j / ||e_j||
```

5. Search the index with `v`. Hits keep `hyde_cosine` components. Scoring `hyde-mean-cosine`.

**Key safety rule.** Hypothetical text is **never a hit**. It is stored in the trace as
`hypothetical_document` with `synthetic=True`. Only real chunks are returned and cited.

**Tests.** `tests/indexing/test_hyde.py`: synthetic text is not a hit (75), the mean vector is the
normalized mean (95), HyDE can rank the "bakery" chunk first where plain search does not (116), errors
keep chat usage (174, 191).

**When it loses.** A wrong hypothetical passage pushes the vector away from the answer. Averaging with the
question softens this but does not remove it.

### 2.20 R19: cross-encoder reranking

**Problem.** Bi-encoders embed query and passage separately. A cross-encoder reads them **together** and
scores the pair, which is more accurate but slower (Nogueira and Cho, arXiv 1901.04085).

**Algorithm.**

1. Check the input: corpus result, ranks 1..n, unique IDs, at most `max_candidates` (default 50).
2. Score every (question, passage) pair with the local model `BAAI/bge-reranker-v2-m3` (adapter
   `sentence_transformers_rerank.py`). Ask for the top `k` (default 5).
3. Validate the reply (`cross_encoder_rerank.py:76-85`): unique valid indexes, finite scores, sorted by
   score descending, ties by lower index.
4. `apply_order` (`rerank.py:95-143`) builds the new list from **input hits only**, appends
   `input_rank` and `rerank_score`, and computes `RankChange` rows (before rank, after rank, moved).
5. Dropped candidates are listed in the trace.

**Worked example.** Input: [A, B, C]. Scores: C 0.92, A 0.40, B 0.01. k = 2. Output: C (moved +2), A
(moved −1). B is dropped and listed.

**Tests.** `tests/indexing/test_rerank_core.py` (apply order keeps provenance, invalid order, added or
modified candidates rejected), `tests/indexing/test_cross_encoder_rerank.py` (order and changes,
unavailable model becomes `TechniqueUnavailableError`, duplicate index invalid). Live: one run, 1 passed
in 22.32 s.

**When it loses.** It cannot rescue a fact the first stage missed. In the live evidence, 14 distractor
scores saturated at the same value, so only "the fact is first" was shown, not a meaningful full order.

### 2.21 R20: LLM listwise reranking

**Algorithm (`llm_rerank.py:64-147`).** One window: at most 10 passages (default), each cut to 600 chars.
Passages get labels `p1..pn`. The model must reply `{"ranking": ["p2","p1",...]}`. Rejection reasons:
`invalid_model_output`, `invalid_ranking`, `empty_ranking`, `unknown_id`, `duplicate_id`. A rejected reply
returns the **input order unchanged** with status `rejected`. Passages the model omitted are appended
(default `unranked="append"`) with an `llm_unranked_appended` flag. Score = 1 / position. The code
comment says it plainly: "derived from list position, not a model probability" (`llm_rerank.py:115`).

**Order probe.** `order_probe` (`llm_rerank.py:168-187`) reranks the list twice, once reversed, and
reports `agreement_at_k` (size of the overlap of the two top-k sets) and `same_order`. This measures
position bias for one input.

**Tests.** `tests/indexing/test_llm_rerank.py`: applied and drop (46), rejected reply (78), non-JSON
rejected with usage (94), injection text and truncation (105), order probe (129). Live: one run, 16.81 s.

**When it loses.** Order sensitivity, cost per call, and a model may follow instructions hidden in a passage.
The code limits the damage to "rejected" or "bad order", never an added chunk.

### 2.22 Retrieval inspection

`inspect_retrieval` (`inspection.py:34-57`) takes named stages (`retrieve`, `fuse`, `select`, `transform`,
`rerank`) and returns a frozen `RetrievalInspection` (version "1"). It rechecks the scope by reading the
index version, refuses mixed versions, and computes `rank_changes` between consecutive stages. Only the
`rerank` stage is forbidden to add candidates (`allow_added = name != "rerank"`), because fusion
legitimately adds candidates from other branches.

**Status.** The library function is done. The **HTTP inspection endpoint is deferred** until runs are
stored (`docs/PROGRESS.md` row P5.5). Tests: `tests/indexing/test_inspection.py` (30, 43, 62).

---

## Part 3. Phase 6: evaluation, context, citations, conversation, judges

### 3.1 Goal

Measure retrieval honestly and make the answer path safer:

- a frozen, reproducible evaluation harness with leakage checks (P6.1),
- context builders that expand or replace hits while keeping provenance (P6.2),
- compression, packing and a deterministic citation check (P6.3),
- conversation rewriting and per-language-pair reports (P6.4),
- a versioned LLM judge with human calibration, and cost/latency reports with TTFT separated (P6.5).

### 3.2 Flow

1. Load a versioned dataset (JSON). Check spans and quotes.
2. Run the leakage check across splits. Errors stop the run.
3. Bind each dataset document to an extraction view; check text hashes.
4. Fingerprint the index (chunk spans and text hashes, index config).
5. Freeze a `RunConfig` (dataset hash, index fingerprint, code version, plugin versions, configs). Its hash
   is the run ID.
6. For each technique and case: retrieve, time it, compute span metrics.
7. Aggregate by split, language, tag, and language pair. Write deterministic `results_json`.
8. Separately: judge answers with a versioned rubric, compare with human labels, and report cost and latency.

```mermaid
flowchart TD
    D[Dataset JSON v1<br/>cases, spans, splits] --> L[Leakage check<br/>exact / Jaccard / shared span]
    L -->|errors| STOP[Stop: leakage]
    L --> B[Bind docs to views<br/>sha256 + quotes]
    B --> FP[Index fingerprint]
    FP --> RC[Frozen RunConfig -> run_id]
    RC --> RUN[Per technique, per case:<br/>retrieve -> EvalHits -> metrics]
    RUN --> AGG[Summaries: split x group<br/>+ language pairs R42]
    RUN --> TIM[Timings kept OUT of results_json]
    AGG --> OUT[results_json deterministic]
    subgraph Answer path
      H[Hits] --> CTX[R21/R22/R25 expand<br/>R23/R24 representations]
      CTX --> CMP[R26 extractive compression]
      CMP --> PK[R27 pack + order]
      PK --> GEN[Grounded generation]
      GEN --> CIT[Claim-citation validator lexical-v1]
      CIT --> J[LLM judge rubric v1]
      J --> HUM[Human labels -> kappa]
    end
```

---

### 3.3 P6.1 Dataset format and splits

**Code.** `packages/evaluation/src/rag_foundry_evaluation/dataset.py`.

- `RelevantSpan` (lines 23-36): `doc_key`, `start`, `end`, `grade` 1-3, and `quote`. The quote length must
  equal `end - start`. Relevance is defined by **source spans**, not by chunk IDs. So the dataset survives
  rechunking.
- `EvalCase` (lines 39-76): question, language (`en`, `ar`, `mixed`), sorted tags, split (`dev`,
  `validation`, `held_out`), `answerable`. Answerable cases need spans; unanswerable cases need none.
  Spans on one document must not overlap.
- `EvalDataset` (lines 79-103): format `rag-foundry.eval-dataset` version `1`, documents with
  `text_sha256` and `length`, unique IDs, spans inside document length.
- Loading rejects duplicate JSON keys and `NaN`. The dataset hash uses canonical JSON (`dataset.py:133-140`).

**Splits.** `dev` is for choosing settings. `validation` is for checking them. `held_out` is **locked**:
`build_run_config` and `run_experiment` both raise `held_out_locked` unless `allow_held_out=True`
(`runner.py:118-119`, `196-197`). The flag is part of the run ID.

### 3.4 P6.1 Leakage check (Jaccard)

**Problem.** If a validation question is a near copy of a dev question, you tuned on your test.

**Algorithm (`leakage.py:59-110`).** For every pair of cases in **different** splits:

1. Normalize: NFC, casefold, NFD, drop combining marks and tatweel, collapse spaces
   (`normalize_question`, lines 43-47). Note: this also removes hamza and madda from alef forms.
2. Equal normalized text → `exact_question` (error).
3. Else token-set Jaccard:

```
J(Q1, Q2) = |T1 ∩ T2| / |T1 ∪ T2|
```

   If J >= threshold (default 0.8) → `near_duplicate_question` (error), value rounded to 6 places.
4. If the two cases have overlapping relevant spans in the same document → `shared_relevant_span`
   (**warning** only). Touching spans do not count.

`raise_on_errors` stops the run on the first error. The run stores the leakage report in `results_json`.

**Worked example (`tests/evaluation/test_leakage.py:38-48`).** "one two ... eight nine" (dev) vs
"one two ... eight ten" (validation): 8 shared tokens, 10 in the union. J = **0.8** → error.
With "... seven ten eleven": 7 shared, 11 in union, J = 0.636 → no finding.

**Open items.** Semantic near-duplicates and document-level corpus leakage are later work (docstring).

### 3.5 P6.1 Span-based retrieval metrics

**Coverage rule.** A span is **found at rank k** when the union of the top-k hits (same document only)
covers at least `threshold` (default 0.8) of its code points. Overlapping hits are counted once
(`_covered`, `metrics.py:62-73`).

**Definitions (`metrics.py:76-132`).** For an answerable case with labelled spans S and `found_rank(s)`:

```
HitRate@k = 1 if any span is found within k, else 0
Recall@k  = |{s : found_rank(s) <= k}| / |S|
RR        = 1 / min found_rank   (0 if none found);   MRR = mean RR over answerable cases
DCG@k     = sum over ranks r <= k of (2^g(r) - 1) / log2(r + 1)
            where g(r) = the highest grade among spans first found at rank r
IDCG@k    = same sum over the ideal grade order (grades sorted descending)
nDCG@k    = DCG@k / IDCG@k
```

Because spans found at the same rank are credited once, at the highest grade, nDCG cannot reach 1 when one
chunk covers several labelled spans. The docstring says this openly.

Unanswerable cases are excluded from every metric denominator and counted separately
(`summarize_group`, `metrics.py:135-156`). Groups are: all, language, tags (identifier, paraphrase,
diacritics, table, ocr), unanswerable (`aggregate`, `metrics.py:159-191`).

**Worked example (`tests/evaluation/test_metrics.py:30-49`).** Spans: s1 = [0,10) grade 2, s2 = [20,30)
grade 1. Hits: 1 other doc; 2 = [0,5); 3 = [5,12); 4 = [20,30); 5 = [40,50).

- s1 is covered 50% at rank 2 and 100% at rank 3 → found at 3. s2 is found at 4.
- HitRate@1 = 0, @3 = 1. Recall@3 = 0.5, @5 = 1. RR = 1/3.
- DCG@3 = (2² − 1)/log2(4) = 1.5. IDCG@3 = 3/1 + 1/log2(3) = 3.631. nDCG@3 = **0.4131**.
- DCG@5 = 1.5 + 1/log2(5) = 1.931. nDCG@5 = **0.5317**.

### 3.6 P6.1 Frozen experiment runner

**Problem.** "Same config reruns reproduce metrics" (roadmap acceptance). We need to prove the inputs did
not change.

**Algorithm (`runner.py`).**

1. `check_binding` (27-43): every dataset doc is bound to a view whose text has the same SHA-256 and length;
   no view used twice; every span quote equals the bound text slice.
2. `index_fingerprint` (46-69): SHA-256 of canonical JSON of the index config plus, per chunk,
   `[doc_key, start, end, sha256(text), parent span]`, sorted. Random chunk UUIDs are **not** included.
3. `build_run_config` (105-150): validate each technique config through the registry, record the plugin
   version and the full resolved config.
4. `run_id` (153-154): `run-` + first 16 hex of SHA-256 of the canonical config.
5. `run_experiment` (178-275): recheck dataset hash, binding, fingerprint, held-out lock, leakage, plugin
   versions. Then for each technique and case: retrieve, map hits to `EvalHit` (doc key, span, rank, score,
   text hash), compute metrics. Exceptions become `status: error` with the error code, not a crash.
6. Usage is collected **per technique and per stage** via `StageSinks`. Index build usage is separate.
7. **Timings are kept out of `results_json`** (236-239). Wall-clock time is not reproducible, so it must
   not break byte-identical reruns. `ttft` is `not_applicable` for retrieval.
8. `git_code_version` (306-319) records HEAD and adds `-dirty` when the tree has changes. A dirty run is
   marked as not reproducible.

**Tests.** `tests/evaluation/test_runner.py`: rerun on two builds is byte-identical (123), fingerprint
equal across fresh builds and excludes random fields (150), fingerprint distinguishes parents (169), run ID
changes with frozen inputs (183), held-out flag in run ID (197), errors before any factory call for invalid
config, index mismatch, changed dataset and leaking dataset (283-382).

**Real output.** `docs/evidence/P6.1/seed_fixture_run.md`: run `run-fb3a2edbae695746`, techniques R02,
R03, R06, splits dev and validation, held_out not run. The code version ends in `-dirty`. Tiny offline
fixture, test-only lexical embedder. Not a benchmark.

---

### 3.7 P6.2 Context retrieval: shared expansion core

All context builders use `context_expansion.py`:

- `load_sources` (104-135) checks the input, the max seed count, the same version, ready state, that every
  view belongs to the index version, and that `source_text[start:end] == hit.text`
  (`expansion_source_mismatch`). **Expanded text is always cut from the source view**, never generated.
- `merge_overlapping` (143-161) merges candidate spans that overlap in the same view and keeps all seeds.
- `assemble` (164-226) walks candidates by best seed rank, enforces `max_total_chars` (later candidates are
  listed in `dropped_for_budget`), recomputes `block_ids` from the source, and emits hits. An unchanged
  span keeps the original chunk ID. A new span gets `ctx_` + 24 hex of SHA-256 of
  `[technique, view, start, end]`. Components `seed_rank` and `expanded_chars` are appended.
- The `ExpansionTrace` records `input_chars`, `output_chars`, every context with its seeds and flags.

### 3.8 R21: sentence windows

**Algorithm (`sentence_window.py:60-126`).** Defaults: `window=1`, `stay_in_paragraph=True`,
`max_window_chars=2000`, `max_total_chars=8000`, `max_seeds=20`.

1. Find sentences (using `sentence_ranges`) inside the paragraph(s) that touch the hit.
2. Find the sentences the hit covers. Add `window` sentences before and after.
3. If the window is longer than `max_window_chars`, shrink the window by 1 and flag `window_reduced`;
   at width 0, fall back to the hit itself with `seed_only`.
4. Merge overlaps, then assemble under the total budget.

**Worked example.** Paragraph "S1. S2. S3. S4." Hit covers S2. Window 1 → S1..S3 span. A second hit on S3
→ S2..S4, which overlaps → merged into S1..S4 with two seeds.

**Tests.** `tests/indexing/test_sentence_window.py` (merge rules, budget, long sentence, Arabic, not-ready).
**When it loses.** Extra tokens around a precise hit; sentence splitting errors on abbreviations or OCR.

### 3.9 R22: parent document retrieval

**Algorithm (`parent_document.py:64-95`).** Each child hit is replaced by its stored parent span (C18).
Children of the same parent collapse into one output at the best child's rank. A parent longer than
`max_parent_chars` (4000) keeps the child (`parent_too_large`). No parent → error by default, or
`keep_child` with flag `no_parent`.

**Tests.** `tests/indexing/test_parent_document.py`: collapse and ranks (147), too-large parent (151),
budget drops second parent (155), missing parent (159), Arabic (163), scope and source mismatch (167).

### 3.10 R25: hierarchical auto-merging

**Rule (`auto_merge.py:36-43`, code 113-133).** For a parent with **m** retrieved children out of **n**
children in the index version, merge if and only if:

```
m / n >= merge_ratio (0.5)   and   m >= min_children (2)   and   parent length <= max_parent_chars (4000)
```

Otherwise children keep their own spans with flag `not_merged:m/n`; merged parents get `merged:m/n`.
Child counts come from scanning the index version (capped by `max_index_chunks=5000`). Two levels only,
not a multi-level tree.

**Worked example.** A parent has 4 children. 2 are retrieved: 2/4 = 0.5 and m = 2 → merge. If only 1 is
retrieved: 1/4 < 0.5 → keep the child.

**Tests.** `tests/indexing/test_auto_merge.py`: defaults, `min_children=1` merges and loses, ratio blocks,
parent too large, index too large.

### 3.11 R23 and R24: multiple representations and contextual enrichment

**Problem.** A chunk may be easier to find through a summary, a question it answers (R23), or a context
prefix that places it in the document (R24, after Anthropic's "contextual retrieval").

**Build (offline step, `representation_build.py`).**

- R23 prompt (lines 27-33): one faithful summary (<= `max_summary_chars`, default 600) and up to
  `n_questions` (default 3) questions, same language, no new facts.
- R24 prompt (lines 36-43): a short context (<= 400 chars) given a document window (<= 20,000 chars centred
  on the chunk, never cutting the chunk start, lines 338-354) and the chunk. The **embedded** text is
  `context + "\n\n" + chunk text`; the **stored synthetic** text is the context alone (line 358).
- A `representation_key` is the hash of technique, builder version, prompt SHA-256, chat provider/model,
  embedding key and config. Rebuilding with the same key is refused before any chat call.

**Search (`representations.py:74-159`).** Embed the question, search representation vectors
(`candidate_k=20`), optionally also original chunk vectors (`include_original`: true for R23, false for R24).
For each chunk keep the **best** (lowest distance) match; ties prefer `original`. Return the **original
chunk** with `representation_cosine` and a `term` like `question:1` that says which representation matched.
The synthetic text appears only in `matches`, marked `synthetic=True`. Chunk text hash is rechecked
(`representation_source_mismatch`).

**What is stored.** Migration `0010_chunk_representations`: `representation_sets` (key, technique,
`generator_json`) and `chunk_representations` (kind `summary|question|context_prefix`, ordinal 0-15, text
1-4000 chars, `text_sha256`, `embedded_input_sha256`, vector). Both tables have no-update triggers.

**Tests.** `tests/indexing/test_representation_retrievers.py` (returns original chunks, include-original
ties, R24 prefix only in matches, kind mismatch, hash mismatch) and
`tests/indexing/test_representation_builders.py` (happy path, invalid outputs, key stability, document
window, injection text stays in user JSON).

**When it loses.** A wrong summary or question pulls the wrong chunk. Build cost is one chat call per chunk.
**Open items.** The R24 lesson records the live smoke as **not run**. Contextual BM25 is not implemented.

---

### 3.12 R26: extractive context compression

**Problem.** Hits are long. We want fewer tokens without rewriting evidence, and without losing dates,
negations, units or conditions.

**Rule `lexical-overlap-v1` (`compression.py:95-108`, code 121-244).**

1. Split each hit into sentences.
2. Keep a sentence if `|content_terms(sentence) ∩ content_terms(question)| >= min_overlap` (default 1).
   Content terms are lexical tokens of length >= 3 that are not stopwords (`evidence_constraints.py:96-97`).
3. With `keep_qualifiers=True`, also keep the **next** sentence after a kept one if it is a qualifier:
   it contains a negation or a condition word (`unless`, `except`, `only`, `if`, `إلا`, `إذا`). Not chained.
4. Budget: walk kept sentences in (hit rank, start) order. Consecutive sentences form one piece. Stop at
   the first sentence that would pass `max_total_chars`; it and all later ones get reason `budget`.
5. Hits with nothing left go to `removed_hits`.
6. `lost_constraints`: evidence constraints present in the input but absent from the output.

**Evidence constraints (`evidence_constraints.py:81-86`).** Hard constraints (numbers, quotes, negations)
plus month words (English and Arabic) plus number+unit pairs (`10 kg`, `3 days`, `5 دولار`).

**Worked example.** Question: "How much does the ferry ticket cost?" Hit: "The ferry ticket costs 12 USD.
It is not refundable. The harbour opens at dawn." Sentence 1 overlaps (`ferry`, `ticket`) → keep.
Sentence 2 has no overlap but contains `not` → kept as `qualifier`. Sentence 3 dropped (`no_overlap`).
Output: "The ferry ticket costs 12 USD. It is not refundable." as one piece; `lost_constraints` is empty.
With `keep_qualifiers=False`, the output is only the first sentence and `lost_constraints = ('not',)`.
(Both runs checked with the real compressor; the same behaviour is tested in `test_compression.py:71, 91`.)

**Provenance.** Each output piece is a **sub-span of the source**. A whole hit keeps its chunk ID; a piece
gets `cmp_` + hash. `kept_sentences` and `input_rank` components are added. Citations on R26 pieces still
resolve exactly (`tests/answering/test_answer_packing_citations.py:189`).

**When it loses.** Lexical overlap misses paraphrased support sentences. Qualifiers more than one sentence
away are lost.

### 3.13 R27: context ordering and packing

**Problem.** The prompt has a token budget. And models may use the middle of a long context less well
(Liu et al., "Lost in the Middle", arXiv 2307.03172).

**Algorithm (`packing.py:88-182`).**

1. Window = configured `context_window_tokens` or the model's context window. A configured value larger
   than the model's fails (`packing_window_exceeds_model`). None at all fails (`packing_no_context_window`).
2. Budget:

```
budget = window - reserve_output_tokens - prompt_overhead_tokens (256) - tokens(fixed_text)
```

3. Walk hits by rank. Cost = estimated tokens (`lab-regex-v1`) + `per_item_overhead_tokens` (16).
   A hit fully contained in a kept hit (same view) is dropped as `contained`. The first hit that does not
   fit stops selection; it and all later ones are dropped as `budget`. Nothing is silently truncated.
4. Arrange the selected hits:
   - `rank`: as is.
   - `source_order`: by view, start, end.
   - `lost_in_middle`: even rank-positions to the front, odd ones to the back reversed.

**Worked example.** Ranks 1..5 with `lost_in_middle`: front = [1, 3, 5], back = [2, 4] reversed = [4, 2].
Prompt order: **1, 3, 5, 4, 2**. The two best items sit at the two ends.

**Answer path.** `service.py:209-223` packs the gate's evidence with `fixed_text = system prompt + question`
and the model's context window; dropped items add the warning `evidence_packed_dropped`. An empty pack
abstains **before** the chat call (`evidence_packing_empty`).

**Tests.** `tests/indexing/test_packing.py` (budget, ordering variants, contained, errors, determinism) and
`tests/answering/test_answer_packing_citations.py` (lost-in-middle order in the real prompt, budget keeps
only S1, empty pack abstains, no window raises before the call).

**Open item.** Token counts are estimates from a lab tokenizer, not the model's tokenizer.

### 3.14 Deterministic claim-to-source citation validator

**Problem.** The answer cites `[S1]`, but does S1 actually support the sentence?

**Rule `lexical-v1` (`packages/answering/src/rag_foundry_answering/claims.py:45-143`).**

1. Claims are sentences of the answer. A marker-only segment joins the previous claim.
2. Markers like `[S1]` or `[S1, S2]` are parsed. Unknown marker → `unknown_marker`; known but not provided
   to the model → `not_provided`. Either gives `invalid_citation`.
3. No marker → `uncited`.
4. Else: every evidence constraint of the claim must appear in the union of the cited texts' constraints
   (else `constraint_missing`), and

```
overlap = |content_terms(claim) ∩ union of content_terms(cited texts)| / |content_terms(claim)|
```

   must be >= `min_overlap` (0.5), else `low_overlap`. Any flag → `unsupported_lexical`.
5. `ok` is true only if there is at least one claim and **every** claim is `supported_lexical`.

**Worked example.** Evidence S1: "The observatory records sea levels every 17 minutes." Claim: "The
observatory records sea levels every 15 minutes [S1]." Term overlap is 1.0 (every content term is in S1),
but the constraints `15` and `15 minutes` are not in S1 → two `constraint_missing` flags →
`unsupported_lexical`. (Checked by running `validate_citations` on these strings.)

**Where it runs.** In `service.py:282-295`, in `warn` mode, after the stricter `check_answer`. It adds
warnings `claim_uncited` and `claim_unsupported_lexical`. It does **not** block the answer.

**Tests.** `tests/answering/test_claims.py`: status order (10), marker merges (37, 95), low overlap (46),
"lexical rule drops negation" (53), Arabic constraints and digits (60), constraints do not join across
cited sources (117).

**When it loses.** It does not read meaning. "X is not Y" vs "X is Y" may both pass if negation words are
outside the claim's constraints. The test at line 53 documents a known lexical limit.

---

### 3.15 R28: conversational RAG

**Problem.** "And when was **it** rebuilt?" means nothing alone. We need a standalone question.

**Algorithm (`packages/indexing/src/rag_foundry_indexing/conversation.py:92-209`).**

1. History comes from the caller. It must all belong to the given `conversation_id`
   (`history_scope_mismatch`) and be in increasing `turn_index` (`history_order_invalid`). Loading history
   by authenticated scope is the **caller's** job.
2. By default only **user** turns are used (`include_assistant=False`). This keeps the model's own earlier
   claims out of the rewrite.
3. Keep the last `max_turns` (6), then drop oldest turns until total length <= `max_history_chars` (4000).
4. No history → status `no_history`, **no model call**, retrieve the question as is.
5. One metered call rewrites the latest question as a standalone question.
6. Guards:
   - lost constraints (vs the latest question) → `constraint_loss`, retrieve with the original;
   - **introduced constraints**: numbers, quotes or negations in the rewrite that appear neither in the
     question nor in the used history → `unsupported_fact` (reason `unsupported_memory_fact`), retrieve
     with the original. Constraint loss wins if both happen.
7. The trace keeps the original turn, history used, history dropped and assistant turns excluded.

**Worked example.** History: "Tell me about the Port Sallow observatory." Question: "When was it rebuilt?"
Rewrite: "When was the Port Sallow observatory rebuilt?" → `applied`. If the rewrite were "When was the
Port Sallow observatory rebuilt after 1998?" and `1998` is nowhere in the history → `unsupported_fact`.

**Tests.** `tests/indexing/test_conversation.py`: English applied (44), unsupported memory fact (67),
constraint loss (85, 99), Arabic follow-up (110), mixed language and digits (137), topic switch (151),
window (172), scope/order/no-history make no requests (185).

**When it loses.** The guards cover numbers, quotes and negations only. A rewrite can attach the wrong
entity and still be `applied`. Live: one run of three conversations.

### 3.16 R42: cross-language RAG (evaluation cohort)

R42 is an **evaluation cohort**, not a retriever. Its catalogue family is `evaluation_cohort`.

**Algorithm (`packages/evaluation/src/rag_foundry_evaluation/languages.py`).**

1. `script_language` (14-35) counts letters by Unicode name: share = Arabic / (Arabic + Latin).
   share >= 0.8 → `ar`; <= 0.2 → `en`; else `mixed`; no letters → `unknown`. It is **script detection**,
   not language identification (any Latin script counts as `en`).
2. Document language = script of the relevant span quotes (`none` for unanswerable cases).
3. Pair = `question language -> document language`, for example `ar->en`.
4. `aggregate_language_pairs` (49-59) produces the same metrics as 3.5, per split and pair.

**Worked example.** Question "متى أعيد بناء المرصد؟" (`ar`) with a relevant quote in English → pair
`ar->en`. Its HitRate and MRR are reported in their own row, never averaged away into "all".

**Evidence.** Fixture of 9 cases, dev only (`docs/evidence/P6.4/cross_language_pairs.md`), plus one local
live run (`cross_language_live.md`). Tests: `tests/evaluation/test_languages.py`,
`tests/evaluation/test_cross_language_report.py` (the committed report must be current).

**Open items.** Per-span declared document language (dataset v2) is not implemented.

---

### 3.17 P6.5 Versioned LLM judge

**Algorithm (`packages/evaluation/src/rag_foundry_evaluation/judge.py`).**

- `JudgeRubric` (22-57) has an ID, version, labels and criteria. The system prompt is built from them and
  hashed (`prompt_sha256`). Any wording change changes the hash.
- Rubric `answer-support` v1 (60-71): labels `supported`, `partially_supported`, `unsupported`. Criteria:
  judge only against the evidence; numbers, names, dates and negations must match exactly.
- `LlmJudge.judge` (193-257) sends question, answer and evidence as JSON (untrusted data). It uses a JSON
  schema with an enum of labels when the model supports structured output. In `stream` mode it collects
  chunks. Output must be exactly `{label, reason}` with a known label; otherwise `invalid_output`.
  Truncation (`finish_reason == "length"`) is also `invalid_output`.
- Each `JudgeVerdict` records rubric ID/version, prompt hash, judge profile and model, mode, raw text
  (<= 500 chars) and usage. Its `source` is fixed to `llm_judge`. "Verdicts are evaluator output, never
  truth" (module docstring).

**Real output.** One live run, `gemma4:e4b`, 6 items × 2 modes, 1 passed in 24.41 s. Complete and stream
gave the same label for each item. Example: j-02 says "every 15 minutes" while evidence says 17 → judged
`unsupported`. One run, n=6, **not an evaluation**.

**Tests.** `tests/evaluation/test_judge.py`: ok, invalid output, fenced JSON, structured preferred, stream,
metering, version pin, item validation.

### 3.18 P6.5 Human labels and agreement (Cohen's kappa)

**Format (`human_labels.py:23-51`).** A `HumanLabelSet` names the rubric and version, the item set and its
SHA-256. Status is `placeholder_not_labeled` (no labels allowed) or `labeled`. Annotator IDs look like
`human-<name>`; each label has `source: "human"` and a date. The placeholder note says: do not fill this
file with model output or author guesses.

**Math (`agreement`, lines 113-213).** Per annotator, over items where the judge is `ok` and the human
labeled:

```
p_o   = (number of items where judge label == human label) / n
p_e   = sum over labels c of (judge_count(c) / n) * (human_count(c) / n)
kappa = (p_o - p_e) / (1 - p_e)        undefined when p_e = 1
```

Fractions are exact (`fractions.Fraction`); the result is rounded to 6 places. Judge `invalid_output` items
and unlabeled items are counted separately, not compared. A confusion table is returned.

**Worked example (`tests/evaluation/test_human_labels.py:123-128`).** 10 items: (S,S)×4, (S,U)×1, (U,S)×1,
(U,U)×4. p_o = 0.8. Judge: 5 S, 5 U. Human: 5 S, 5 U. p_e = 0.25 + 0.25 = 0.5. kappa = 0.3/0.5 = **0.6**.
If all labels are the same class, p_e = 1 and kappa is `undefined_chance_agreement_1`.

**Status.** The committed file `tests/evaluation/data/human_labels_answer_support_v1.json` is a placeholder.
**0 human labels. Agreement: not yet measured.** This is why P6.5 is still in progress.

### 3.19 P6.5 Cost and latency, TTFT separated

**Timing (`timing.py`).** `TimingRecorder.wrap(model, stage)` returns a proxy chat model.

- `complete`: records `total_ms`; `ttft_ms` is None.
- `stream` (84-100): records `total_ms` and `ttft_ms` = time to the **first non-empty delta**. `ok` means
  a usage-carrying chunk was seen.
- `cold` is true for the first call per (stage, profile) in the process.

**Report (`cost_latency.py`).** `summarize_timings` (37-66) gives per stage: calls, failed, cold ms, warm
median, total median and max, TTFT median, and a TTFT status: `not_applicable` (no stream calls),
`measured`, or `no_tokens`. `render_cost_latency` joins this with usage (input/output tokens, cost, or
`unknown` cost) and states in its header that latency is wall-clock, not reproducible, and **not part of
`results_json`**.

**Real output (live judge run).** `judge_complete`: cold 15,311.652 ms, warm median 789.916 ms, TTFT
`not_applicable`. `judge_stream`: cold 752.227 ms, warm median 782.293 ms, TTFT median 417.880 ms
(`measured`). Cost 0 (local Ollama). Whether Ollama had the model loaded before was not controlled.

**Tests.** `tests/evaluation/test_cost_latency.py`: complete timing, stream timing, early stop and error,
stages and profiles, summary, render, runner timings.

---

## Part 4. Quick reference

| ID | Name | File | Key default | Live run? |
|---|---|---|---|---|
| R03 | BM25 | `indexing/bm25.py` | k1=1.2, b=0.75 | n/a (no model) |
| R04 | PostgreSQL FTS | `indexing/fts.py` | simple, and, ts_rank_cd norm 0 | db test only |
| R05 | Learned sparse | `indexing/sparse.py` | opensearch multilingual v1 | yes, 8 docs |
| R06 | Hybrid | `indexing/hybrid.py` | R03+R02, branch_k 20, R07 | no |
| R07 | RRF | `indexing/fusion.py` | rrf_k 60 | n/a |
| R08 | Weighted | `indexing/fusion.py` | min-max, 1/n weights | n/a |
| R09 | MMR | `indexing/mmr.py` | λ 0.5, embedding | n/a |
| R10 | Dedup | `indexing/selection.py` | exact, span 0.5, Jaccard 0.8 | n/a |
| R11 | Filters | `indexing/metadata_filter.py` | post-filter | n/a |
| R12 | Self-query | `indexing/self_query.py` | temp 0, on_invalid fail | 1 run |
| R13-R18 | Query transforms | `indexing/rewrite.py` etc. | temp 0 (HyDE 0.7) | 1 run |
| R19 | Cross-encoder | `indexing/cross_encoder_rerank.py` | bge-reranker-v2-m3, 50 cand. | 1 run |
| R20 | LLM rerank | `indexing/llm_rerank.py` | 10 cand., 600 chars | 1 run |
| R21 | Sentence windows | `indexing/sentence_window.py` | window 1 | n/a |
| R22 | Parent document | `indexing/parent_document.py` | 4000 chars | n/a |
| R23/R24 | Representations | `indexing/representations.py` | candidate_k 20 | R24 not run |
| R25 | Auto-merge | `indexing/auto_merge.py` | ratio 0.5, min 2 | n/a |
| R26 | Compression | `indexing/compression.py` | min_overlap 1 | n/a |
| R27 | Packing | `indexing/packing.py` | rank order, 256 overhead | n/a |
| R28 | Conversational | `indexing/conversation.py` | 6 turns, user only | 1 run |
| R42 | Cross-language cohort | `evaluation/languages.py` | 0.8 / 0.2 script share | 1 run |

## Part 5. Open items across both phases

1. **Human calibration.** 0 human labels. Judge-human kappa is not measured. P6.5 stays in progress.
2. **No benchmarks.** All metric tables come from tiny fixtures. The paired R06 comparison used a test-only
   embedder and a flat dev sweep (weight chosen by tie-break).
3. **Inspection API.** The HTTP endpoint is deferred until runs are stored.
4. **Arabic lexical gaps.** BM25 has no stemmer or clitic split; FTS `simple` does not normalize Arabic.
5. **Self-query date wording.** The prompt calls `created_to` exclusive; the code treats it as an
   inclusive last day.
6. **Decomposition dependencies** are recorded but not executed in order.
7. **Filters** are post-filters; language and section are not filterable.
8. **R24 live smoke** is recorded as not run; contextual BM25 is not implemented.
9. **Packing tokens** are estimates from a lab tokenizer.
10. **Citation validator** is lexical only and runs in warn mode.
11. **Leakage check** has no semantic near-duplicate or document-level check.
12. **Runs from a dirty tree** are marked `-dirty` and are not reproducible.
