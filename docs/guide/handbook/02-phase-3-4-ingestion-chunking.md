# RAG Foundry course notes: Phase 3 (ingestion and thin slice) and Phase 4 (chunking curriculum)

Status line for the narrator. Phase 3 and Phase 4 are built, reviewed and tested. Phase 3 has live runs on local Ollama. Phase 4 has one live Ollama smoke run for the model-based chunkers (2026-12-07). Nothing here is benchmarked. The P4.5 span report is an offline fixture comparison with 4 to 5 cases per cohort. C11 (page and layout blocks) is still `planned`: it has no code. Source: `docs/PROGRESS.md` rows P3.1 to P3.7 and P4.1 to P4.5 (lines 65-74, 111-112).

How to read the code references: `path:start-end` are real line ranges in the repo on branch `p1/toolchain-and-skeleton` (2026-12-08). Code excerpts are short. Worked examples marked "real output" were produced by running the repo code offline (no network, no models). Examples marked "illustrative" are hand-made.

A word we use all the time: **code point**. A code point is one Unicode character number, like U+0628 (Arabic letter beh). Python `str` indexes code points. PostgreSQL `char_length` counts code points. JavaScript counts UTF-16 units, which is different for emoji. RAG Foundry measures every offset in code points, so Python, PostgreSQL and the JSON contracts agree.

---

# Part 1. Phase 3: ingestion, anchors, a minimal index, and the thin slice

## 1.1 Goal

Phase 3 builds the first end-to-end path:

1. Take a file (txt, Markdown, HTML, PDF text layer).
2. Store it once, by content hash, as an immutable version.
3. Extract a canonical text plus blocks, with an offset map back to the source.
4. Make source anchors: stable pointers to an exact quote.
5. Chunk with C05, embed through the provider port, store vectors in pgvector.
6. Answer a question with R02 dense retrieval, cite sources with `[S1]` markers, or abstain.

The roadmap done criteria (`docs/plan/ROADMAP.md:39-45`):

- P3.1: re-upload of the same bytes dedups; changed bytes create a new version.
- P3.2: normalized text maps back to original code-point offsets in tests.
- P3.3: an anchor resolves to the exact quote after a rechunk.
- P3.4: a known fact is retrieved in top-k on the fixture; chunk spans are inspectable.
- P3.5: a cited answer on Ollama; an unanswerable question abstains; citations resolve to anchors.
- P3.6 and P3.7 are follow-ups: runtime settings, prompt store, unit of work, FastAPI lifespan.

## 1.2 The flow in numbered steps

1. Client sends `POST /api/v1/projects/{project_id}/documents` with one multipart file.
2. The API takes scope (tenant, project) from the authenticated context, never from the body.
3. `IntakeService` checks media type, filename and content while it streams bytes into a staging file and hashes them.
4. The object store commits the bytes under a key built from scope and SHA-256. Same bytes, same key.
5. The SQL repository creates a document and version 1, or returns the existing version (dedup), under an advisory lock.
6. Extraction (CLI in P3; later also a worker job behind `POST .../extractions`) reads the bytes, verifies the hash, runs the extractor, builds canonical text, blocks and an offset map, and stores a JSON payload in the object store plus one row in `extraction_views`.
7. `rag-foundry-index build` runs C05 over the canonical text, embeds chunks in batches, writes `index_versions`, `index_version_views` and `chunks` rows, then marks the version `ready`.
8. Client sends `POST /api/v1/projects/{project_id}/runs` with a question, `technique_id` (R01 or R02) and `index_version_id`.
9. `LocalRunner` loads settings and the active prompts, builds the local model chain, and calls `AnswerService`.
10. R02 embeds the question, runs exact cosine top-k in PostgreSQL, the gate filters by `min_score`, evidence goes into nonce-delimited blocks, the model answers.
11. The answer is checked: markers well formed, known, and each cited chunk's anchors resolve `exact`. Otherwise the run abstains with a reason.
12. The response returns the answer, citations (each a list of source anchors), evidence, pins and usage.

```mermaid
flowchart TD
  U[Client] -->|POST /documents multipart| A[API documents.py]
  A --> I[IntakeService.ingest]
  I -->|stream + sha256| OS[(LocalObjectStore t/.../sha256/ab/abcd...)]
  I -->|advisory lock, dedup| DB1[(documents, document_versions)]
  X[rag-foundry-extract or worker job] --> E[ExtractionService.extract]
  E -->|read + verify hash| OS
  E -->|extractor + CANONICAL_V1 + offset map| P[payload JSON]
  P --> OS
  E --> DB2[(extraction_views)]
  IX[rag-foundry-index build] --> S[IndexService.build]
  S -->|C05 spans| S
  S -->|embed batches via provider port| EM[Ollama bge-m3]
  S --> DB3[(index_versions, index_version_views, chunks + vector)]
  U -->|POST /runs| R[LocalRunner.run]
  R --> AS[AnswerService.answer]
  AS -->|R02 exact cosine top-k| DB3
  AS -->|gate, nonce prompt| CH[Ollama chat]
  AS -->|anchors_for_span + resolve| AN[AnchorService]
  AN --> OS
  AS -->|answered or abstained| U
```

## 1.3 P3.1 Document intake

### Problem
We need each uploaded file stored once, never changed, and tied to one tenant and project. A second upload of the same bytes must not create a new version. A changed file must create version 2. Bad input (wrong type, broken UTF-8, huge file, dangerous filename) must be rejected before it becomes data.

### Algorithm, step by step
1. Open a read-only unit of work. Check that the project exists in this scope. If a `document_id` was given, check it belongs to this scope (`intake.py:36-40`).
2. Parse the declared media type. Only `text/plain`, `text/markdown`, `text/html`, `application/pdf`. A `charset` parameter must be UTF-8 (`media.py:28-41`).
3. Validate the filename: NFC normalize, 1 to 255 code points, no `/` or `\`, no control characters, no bidi override or isolate controls (`media.py:44-53`). ZWNJ, ZWJ, LRM, RLM and ALM stay allowed, because Arabic and Persian names need them (comment at `media.py:23`).
4. Build a `ContentInspector`. The extension must match the type (`media.py:59-61`).
5. Stream the bytes. Each chunk goes through the inspector and then into the staging file (`intake.py:45-50`). For PDF, the first five bytes must be `%PDF-`. For text, no NUL byte, and an incremental strict UTF-8 decoder must accept every chunk (`media.py:70-84`). This works even when a multi-byte Arabic letter is split across two network chunks, because the incremental decoder keeps the partial bytes.
6. While staging, the store counts bytes and updates SHA-256. Over `max_bytes` raises `UploadTooLargeError`; zero bytes raises `EmptyUploadError` (`local_store.py:132-168`).
7. `finish()` reports the encoding: `utf-8-sig` if the file starts with a BOM, else `utf-8` (`media.py:86-95`).
8. Build the key `t/{tenant}/p/{project}/sha256/{first two hex}/{sha256}` (`local_store.py:83-88`). Commit: if the target already exists with the same hash, the staged file is discarded (dedup at file level), else fsync, chmod read-only, and atomic rename (`local_store.py:170-200`).
9. Open a write unit of work. Without `document_id`, call `create_document_or_get`; with it, call `add_version_or_get`. Commit (`intake.py:65-71`).
10. If anything fails before commit, discard the staged file, shielded from cancellation (`intake.py:72-75, 89-93`).

### How dedup by SHA-256 works in the database
`create_document_or_get` takes a PostgreSQL transaction advisory lock on a hash of `'sha:' + project_id + ':' + sha256` (`repository.py:28-31, 163`). Two parallel uploads of the same bytes now run one after the other. Then it looks for any version in this tenant and project with this hash. If it finds one, it returns that document and version with `created_version=False`. If not, it inserts a document and version 1 (`repository.py:159-199`).

`add_version_or_get` locks on the document ID instead (`repository.py:201-231`). If this document already has a version with the same hash, it returns it. Otherwise it inserts `max(version_number) + 1`.

The API maps this to HTTP: 201 for a new version, 200 for a dedup (`apps/api/src/rag_foundry_api/documents.py:89-91`).

```python
# packages/storage/src/rag_foundry_storage/sql/repository.py:163-176 (short)
await session.execute(_SHA_LOCK, {"project_id": scope.project_id, "sha256": new.sha256})
match = (await session.execute(
    select(DocumentVersionRow).where(
        DocumentVersionRow.tenant_id == scope.tenant_id,
        DocumentVersionRow.project_id == scope.project_id,
        DocumentVersionRow.sha256 == new.sha256,
    ).order_by(DocumentVersionRow.created_at, DocumentVersionRow.id).limit(1)
)).scalar_one_or_none()
```
Line by line: the lock makes check-then-insert safe. The filter always includes tenant and project, so the same bytes in another project are a separate document (test `test_same_bytes_other_project_is_separate`). The `order_by` makes the result deterministic if two old versions share a hash.

### Worked example (illustrative)
- Upload `notes.md` (sha `ab12...`): 201, document D, version 1.
- Upload the same bytes again as `copy.md`: 200, `deduplicated: true`, same D and version 1. The filename of the second upload is not stored.
- Upload edited bytes to `POST .../documents/D/versions`: 201, version 2.
- Upload `تقرير.md` (Arabic name): accepted. The name is NFC normalized and stored as-is (test `test_pdf_and_arabic_filename_stored`).

### What is stored
- Object store: `t/<tenant>/p/<project>/sha256/<aa>/<sha256>`, read-only file.
- `documents(id, tenant_id, project_id, display_name, created_at)`.
- `document_versions(id, tenant_id, project_id, document_id, version_number, sha256, size_bytes, media_type, text_encoding, original_filename, object_key, created_at)` with `UNIQUE (document_id, version_number)` and `UNIQUE (document_id, sha256)` (migration `0001_document_intake.py:40-69`).
- A trigger rejects any UPDATE on `document_versions`, and another rejects scope changes on `documents` (`0001_document_intake.py:71-86`). Immutability is enforced by the database, not only by Python.
- Foreign keys are composite: `(tenant_id, project_id, document_id)` must exist in `documents`. A row cannot point across tenants.

### Tests that prove it
- `tests/ingestion/test_intake.py::test_done_criterion_dedup_and_versioning` (the roadmap criterion).
- `test_same_bytes_other_project_is_separate`, `test_unknown_project_and_foreign_document_never_read_stream`, `test_rejected_uploads_leave_no_files`, `test_commit_failure_discards_staged`.
- `test_ingest_stream_and_object_store_calls_have_no_open_uow` (P3.7 rule: no file I/O while a transaction is open).
- PROGRESS: `pytest -m db` 19 passed, 1 skipped on Postgres 18; manual HTTP upload 201.

### Trade-offs and limits
- Dedup is exact bytes. A re-saved file with a different line ending is a new version.
- The local store documents a time-of-check/time-of-use window between symlink checks and rename (`local_store.py:6-7`). An attacker with write access to the store directory is out of scope.
- Encodings other than UTF-8 are rejected, not converted.

## 1.4 P3.2 Extraction views and normalization with offset maps

### Problem
Retrieval and models need clean text. Citations need the original. These two wants fight. If we clean the text, offsets move. RAG Foundry keeps both: a **canonical text** for work, and an **offset map** from canonical code points back to source code points. A separate **search view** folds Arabic letters for matching, with its own map.

### The offset map data structure
File: `packages/domain/src/rag_foundry_domain/offsets.py`. A map goes from normalized (n) to original (o). It is a flat `array('q')` of 5 integers per segment: `n0, n1, o0, o1, kind` (`offsets.py:1-20`). Three kinds:

- `CP`: equal lengths, exact per code point. Adjacent CP runs merge.
- `ATOMIC`: any lengths, never split. Zero normalized length means deletion. Zero original length means insertion.
- `ATTACH`: deletion of marks that belong to the preceding character (zero normalized length).

The builder (`offsets.py:39-49`) appends segments in order and merges neighbours of the same CP or ATTACH kind, so a mostly-clean text has very few segments.

### How a range is mapped (and inverted)
`to_original(start, end)` and `to_normalized(start, end)` share one function, `_map` (`offsets.py:184-225`). It swaps columns to go the other way. That is the inversion: the same segments read in reverse.

1. Binary-search the segment that holds `start` and the one that holds `end - 1` (`_find`, `offsets.py:164-174`).
2. Inside a CP segment, move by the same distance (exact).
3. Inside an ATOMIC segment, widen to the whole segment. If the range started or ended inside it, mark `exact=False`.
4. Going forward to original, if the range ends exactly where an ATTACH deletion follows, extend the end over it (`offsets.py:215-219`). So a base letter takes its deleted harakat with it.
5. Return `MappedRange(start, end, exact)`.

### How maps are chained
Each normalization step returns `(text, map)`. `apply()` composes the maps (`normalize.py:286-299`): `acc = m.compose(acc)`. `compose` (`offsets.py:229-290`) walks both segment lists at once and merges any non-CP overlap into one ATOMIC segment, so composition never invents precision.

### The steps (`packages/ingestion/src/rag_foundry_ingestion/normalize.py`)
- `newlines` (`:53-57`): `\r\n` becomes `\n` (ATOMIC 1 to 2); lone `\r` becomes `\n` (CP).
- `nfc` / `nfkc` (`:91-129`): the key trick. Split the text into groups at "boundary" code points: a starter that is not combining and cannot be the second half of a composite (`_is_boundary`, `:79-88`). Normalize each group alone. If a group is unchanged, or 1 code point became 1 code point, it is CP. Else it is one ATOMIC segment. At the end the code checks the joined result equals `unicodedata.normalize(form, text)` and raises if not (`:117-118`). So code-point offsets are kept exactly where text did not change, and only real composition sites become atomic.
- `casefold` (`:141-146`): if length is unchanged, identity; else only expanding characters (like German sharp s to "ss") become ATOMIC.
- `strip_format` (`:159-162`): deletes Unicode `Cf` characters (ZWJ, bidi marks, etc.) as ATOMIC deletions.
- `strip_tatweel` and `strip_harakat` (`:165-176`): delete U+0640 and U+064B-065F, U+0670 as ATTACH deletions, so they stay with the letter before them.
- `fold_alef`, `fold_yeh`, `fold_kaf`, `fold_digits` (`:181-199`): 1:1 translations (alef with hamza or madda to bare alef; alef maqsura and Farsi yeh to yeh; Farsi kaf to kaf; Arabic-Indic and Extended digits to ASCII). Identity map, because 1:1 keeps every offset.
- `whitespace` (`:214-237`): leading and trailing runs are deleted; a single space-like code point becomes U+0020 (CP); longer runs become one space (ATOMIC).

Two profiles (`normalize.py:254-272`):
- `canonical-v1 = [newlines, nfc]`. This is the stored canonical text. Only NFC is not lossy.
- `search-ar-en-v1 = [nfkc, casefold, nfkc, strip_format, strip_tatweel, strip_harakat, nfkc, fold_alef, fold_yeh, fold_kaf, fold_digits, whitespace]`. The second and third `nfkc` keep the profile idempotent after deletions bring a base next to a mark.

Note: the search profile is not stored in P3. It is applied on demand (tests show the round trip). Later lexical retrievers have their own text views.

### Worked example 1: canonical map (real output)
Input raw text: `"Café\r\nOK"` (e plus combining acute, then CRLF).
`apply(CANONICAL_V1, raw)` gives text `"Café\nOK"` and map segments:
```
[[0,3,0,3,CP], [3,4,3,5,ATOMIC], [4,5,5,7,ATOMIC], [5,7,7,9,CP]]
```
Read it: canonical 0-3 ("Caf") is raw 0-3. Canonical 3-4 ("é") is raw 3-5 (e + U+0301). Canonical 4-5 ("\n") is raw 5-7 (CR LF). `to_original(3,4)` returns `(3, 5, exact=True)`: the whole composed letter.

### Worked example 2: Arabic search view (real output)
Original: `المَــدرسة أحمد ١٢` (fatha after mim, two tatweels, alef with hamza, Arabic-Indic digits).
Search text: `المدرسة احمد 12`. Map:
```
[[0,3,0,3,CP], [3,3,3,6,ATTACH], [3,15,6,18,CP]]
```
Only one non-CP segment exists: the fatha plus two tatweels after "الم" are an ATTACH deletion of 3 code points. The alef fold and digit fold are 1:1, so they need no segment.
- Search hit `احمد` maps back to original `(11, 15)` = `أحمد`, exact.
- Search hit `12` maps back to `(16, 18)` = `١٢`, exact.
- Search hit `مدر` maps back to `(2, 8)` = `مَــدر`. The end did not need extension, but the start of "د" sits after the ATTACH run, so the original slice includes the fatha and tatweels. The user sees the real source.

### How extractors use maps
All extractors are pure functions over bytes (`extract/base.py:1-5`). Each builds a **raw** text, a `raw_map` (raw to decoded source) and raw blocks. Then `finish()` (`extract/base.py:109-172`) does the shared work:
1. `apply(CANONICAL_V1, raw)`.
2. Move every raw block to canonical offsets with `to_normalized`, and reject empty or overlapping blocks (`:130-149`).
3. Compose `norm.map.compose(raw_map)` into `source_map`: canonical to source (`:163`).

Per format:
- `txt` (`extract/plain.py:23-42`): raw = decoded text; blocks = runs of non-blank lines; identity raw map.
- `markdown` (`extract/markdown.py:37-108`): a stdlib line scanner. ATX headings become `heading` blocks with a section path stack; fenced code becomes `code`; other runs become `paragraph`. Markup is kept verbatim. Known limits: setext headings, lists, tables and block quotes are paragraphs (`:3`).
- `html` (`extract/html.py`): selectolax Lexbor parser plus an **alignment layer**. Text nodes are aligned character by character with the source; entities like `&amp;` become ATOMIC segments. If alignment fails, it raises `alignment_failed`, never guesses (`:1-13`). A cost guard rejects pathological input (`html_too_complex`).
- `pdf-pypdfium2` (`extract/pdf.py:102-152`): one `page` block per page with text; pages joined by `"\n\n"`. The separator is an ATOMIC **insertion** (`builder.atomic(2, 0)`, `:135-139`), so it maps to no source text. Source space is `pdf_page_text`, not file bytes. No OCR. PDFium runs in-process under a lock.

### The extraction service
`ExtractionService.extract` (`extraction.py:45-106`):
1. Build the identity key `(document_version_id, extractor, extractor_version, profile_id, unicode_version)`. If a view exists, return it (`:54-63`). Same key, same view.
2. Read the stored bytes and verify size and SHA-256 again (`:119-135`).
3. Run the extractor in a thread.
4. Serialize the payload (canonical text, blocks, source map, page starts), read it back once to prove it parses (`:87-88`), hash it, store it content-addressed (`:89-91`).
5. Insert the `extraction_views` row in a short write transaction.

`read_payload` (`extraction.py:158-174`) checks scope, checks the key equals `key_for(scope, payload_sha256)`, and re-hashes the bytes. A tampered payload raises `integrity_mismatch`.

### What is stored
- Object store: payload JSON under its own SHA-256 key.
- `extraction_views` (migration `0002_extraction_views.py:17-49`): `extractor, extractor_version, profile_id, unicode_version, canonical_sha256, char_count, block_count, page_count, payload_sha256, payload_key, payload_schema_version, warnings`. `UNIQUE (document_version_id, extractor, extractor_version, profile_id, unicode_version)`. A trigger rejects updates.

Why `unicode_version` is in the key: NFC results can change between Unicode versions. A Python upgrade with new Unicode data creates a new view instead of silently changing offsets.

### Tests
- `tests/ingestion/test_extraction_service.py::test_done_criterion_markdown` and `test_done_criterion_html`: search hit to canonical to source, exact. The HTML test checks that `&` maps back to `&amp;` and an Arabic word written as `&#x645;...` entities maps to the full entity range.
- `tests/ingestion/test_normalize.py`: NFC reorders marks as one atomic segment, alef madda, Hangul, casefold expansion, strip kinds, boundary invariants over all code points.
- `tests/domain/test_offsets.py`: validation, ATTACH extension rules, compose.
- PROGRESS: db tests 30 passed, 1 skipped; live CLI run on compose testdb.

### Trade-offs and limits
- The search profile is lossy: you never rebuild text from it, you only map positions back.
- ATOMIC segments widen ranges. A hit in the middle of a CRLF pair maps to both characters. That is correct, but coarse.
- The Markdown extractor does not understand lists or tables as blocks. Tables are handled later by C12 on the text.
- HTML: `<template>`, CDATA in svg/math and parser-moved table text fail with `alignment_failed`.
- PDF: text layer only; no OCR; a native crash can take down the worker (noted in `extract/pdf.py:1-6`).

## 1.5 P3.3 Source anchors and the resolver

### Problem
A citation must survive rechunking. If a citation points to "chunk 17", it breaks the moment we change chunk size. So anchors point to the **extraction view**, a **block** and a **code-point range inside that block**, plus the quote itself. `docs/architecture/SOURCE_ANCHORS_AND_MEDIA.md` section 1 states this rule: source identity is separate from retrieval identity.

### Anchor shape
`SourceAnchor` (`packages/contracts/src/rag_foundry_contracts/source.py:89-109`): `anchor_id`, `source` (namespace, document, version, view), `block_id`, `section_path`, `text_range` (block-relative), `exact`, `prefix`, `suffix`, `page_index`, `page_label`, `regions`, `precision`, `warnings`.

### Making an anchor
`make_anchor` (`anchors.py:49-82`):
1. Find the block. Take `block_text = canonical[block.start:block.end]`.
2. Reject empty or out-of-range ranges.
3. `exact = block_text[start:end]`; `prefix` and `suffix` are up to 32 code points of context, clipped to the block.
4. `anchor_id = "anc_" + sha256(json(["anchor-id-v1", namespace, doc, version, view, block, start, end]))[:32]` (`anchors.py:24-39`). Same inputs, same ID, forever.

`anchors_for_span` (`anchors.py:85-113`) turns a chunk span (document-level canonical offsets) into one anchor per overlapping block, clipped to the block. A chunk that crosses a paragraph break gives two anchors. A span that touches no block raises `no_block_in_span`.

### Resolving an anchor
`resolve_anchor` (`anchors.py:116-159`) checks, in order, and returns a typed reason:
1. Namespace matches, else `unavailable / foreign_namespace`.
2. Same document, version and view, else `mismatch / source_mismatch`.
3. Precision is `exact_text` with a range and quote and no regions, else `unsupported_precision`.
4. Block exists, else `block_not_found`.
5. Range in bounds, else `range_out_of_bounds`.
6. `block_text[start:end] == exact`, else `quote_mismatch`.
7. Prefix and suffix match, else `prefix_mismatch` / `suffix_mismatch`.
8. Page index matches, else `page_mismatch`.
9. Otherwise `exact`.

There is no fuzzy search. A quote that does not match is a mismatch, not a "best guess". This is deliberate: a wrong citation is worse than no citation.

`AnchorService.resolve` (`anchor_service.py:57-112`) groups anchors by view, refuses more than `max_views` (10) views per call, loads each payload once, and maps a missing view to `not_found` and a broken payload to `integrity_error`. Scope comes from the caller; a view from another tenant is just "not found".

The API route is `POST /api/v1/projects/{project_id}/anchors:resolve` (`apps/api/src/rag_foundry_api/anchors.py:13-29`).

### Worked example (real output, Arabic)
Canonical text has a heading, an English paragraph and an Arabic paragraph `الشاي بخمسة ريالات.` as block `b00002`. Anchor the word `بخمسة`:
```
anchor_id = anc_d7b55b763659c5e1c96affbee1baba8e
text_range = 6..11  exact = 'بخمسة'  prefix = 'الشاي '  suffix = ' ريالات.'
resolve -> exact
```
A span from inside the English paragraph to inside the Arabic paragraph gives two anchors:
```
b00001 4..23 'tea costs 5 riyals.'
b00002 0..5  'الشاي'
```
If the text is changed so `بخمسة` becomes `بستة`, resolve returns `quote_mismatch`.

### The rechunk done test
`tests/ingestion/test_anchor_rechunk.py::test_anchors_resolve_across_synthetic_rechunkings` and `tests/ingestion/test_anchor_rechunk_c05.py::test_c05_rechunk_preserves_fact_anchors`. The fixture has an Arabic sentence with harakat and tatweel, a mixed line with an emoji, and a repeated paragraph. Facts are anchored, then the text is chunked two different ways (C05 size 40 with overlap 10, and size 120 with no overlap). The test checks the chunk sets differ, and that every fact anchor still resolves exactly and serializes the same. This works because the anchor never mentions a chunk.

### What is stored
Anchors are not stored in a table in P3. They are computed on demand from chunk spans and the payload. Chunks store `start_cp`, `end_cp` and `block_ids`; anchors are derived again at answer time.

### Trade-offs and limits
- Geometry: P3.3 deferred page regions. They arrived in P9.2b (ADR-0031, migration 0023) as per-character boxes and `anchors:regions`; Arabic PDF geometry is untested and there is no OCR (PROGRESS line 115).
- Anchors are bound to one extraction view. A new extractor version is a new view, so old anchors resolve against the old view (still stored), not the new one.
- The 32-code-point context is a check, not a search key.

## 1.6 P3.4 Minimal index: C05, embeddings, R02 and R01

### C05 recursive character chunker

**Problem.** Fixed cuts break sentences. C05 prefers big natural breaks first (paragraphs), then smaller ones (lines, sentence ends, clauses, spaces), and only cuts mid-word as a last resort.

**Separators** (`recursive.py:11-25`): `"\n\n"`, `"\n"`, `". "`, `"! "`, `"? "`, `"؟"` (U+061F Arabic question mark), `"۔"` (U+06D4 Arabic full stop), `"; "`, `"؛"` (U+061B Arabic semicolon), `", "`, `"،"` (U+060C Arabic comma), `" "`, `""`.

**Algorithm** (`recursive.py:58-140`):
1. `split(start, end, level)`: if the range fits `chunk_size`, keep it as a piece with this level.
2. Else take the separator at index `level`. (Note: the level picks the separator. If that separator is not present, it recurses with `level + 1`.) Cut after each occurrence; the separator stays at the end of its piece (`:79-89`).
3. Pieces still too big recurse with `level + 1` (`:93-97`).
4. Level of `""` means hard cut every `chunk_size` code points, moved left so it never splits a base from a combining mark, a ZWJ or variation selector, or a CR from LF (`:67-78`, `_unsafe_boundary :143-149`).
5. Merge: walk pieces in order, and grow the current chunk while `end - chunk_start <= chunk_size` (`:101-108`). Merging can cross separators.
6. Overlap: for each chunk after the first, find the earliest piece of the previous chunk whose start is within `chunk_overlap` of the previous end, and move the start back there if the chunk still fits (`:113-126`). Overlap is in whole pieces, not raw characters.
7. Trim whitespace at both ends; skip empty chunks and chunks whose end does not move forward (`:127-132`).
8. `split_level` = the deepest separator level used in the chunk. Level 0 means a paragraph cut; high levels mean the text had to be cut finely.

Config: `chunk_size` 800 (32 to 8000), `chunk_overlap` 100, and overlap must be at most `chunk_size // 4` (`recursive.py:28-43`).

```python
# packages/chunking/src/rag_foundry_chunking/recursive.py:113-126
if index and self.config.chunk_overlap:
    prior_start, prior_end, prior_pieces = merged[index - 1]
    overlap_start = next(
        (piece_start for piece_start, _, _ in prior_pieces
         if prior_end - piece_start <= self.config.chunk_overlap and piece_start > previous_start),
        start,
    )
    proposed_start = min(start, overlap_start)
    if end - proposed_start <= self.config.chunk_size:
        start = proposed_start
```
The `piece_start > previous_start` guard makes starts strictly increase, so overlap never produces a chunk contained in the previous one.

**Worked example (real output).** Text: `"Short intro.\n\nThe library opens at nine. It closes at five. Children are welcome.\n\nLast line here."`, `chunk_size=40, chunk_overlap=10`:
```
C05 0..12  level 0 'Short intro.'
C05 14..40 level 2 'The library opens at nine.'
C05 41..59 level 2 'It closes at five.'
C05 60..98 level 2 'Children are welcome.\n\nLast line here.'
```
The middle paragraph is too long, so it splits at level 2 (`". "`). The last chunk merges a sentence and the next paragraph because together they fit in 40. Overlap did not apply here: no previous piece started within 10 code points of the previous end.

**Arabic note.** `test_arabic_separators_use_expected_levels` checks that `؟`, `؛` and `،` are used at their levels.

### Embedding and building the index
`IndexService.build` (`packages/indexing/src/rag_foundry_indexing/service.py:43-157`):
1. Refuse more than 100 views, duplicate views, or an embedder with no dimension.
2. Load views (read-only UoW), then load payloads (outside the UoW: P3.7 rule).
3. Canonical config JSON for the chunker (sorted keys) and an `embedding_key`.
4. For each view, run the chunker on `ChunkInput(text=canonical_text, blocks=...)`. A span that overlaps no block is counted as `unanchored` and skipped (`:89-92`). Kept spans record their `block_ids`.
5. Insert `index_versions` with state `building` and commit.
6. Embed in batches (`embed_batch_size`, default 32) with `input_type="document"`; check the vector count; insert chunk rows per batch in a short transaction (`:116-144`).
7. Mark `ready`. On any error, mark `failed` in a new UoW, then re-raise (`:148-155`).

`embedding_key_for` (`packages/domain/src/rag_foundry_domain/indexing.py:161-171`) is SHA-256 of `{scheme: embedding-key-v1, provider, model, embedding_dim, distance: cosine, preprocessing: none}`. `corpus_sha256_for` hashes sorted `view_id:payload_sha256` lines (`:174-176`).

### What is stored (migration `0003_minimal_index.py`)
- `CREATE EXTENSION IF NOT EXISTS vector` (`:18`).
- `index_versions` (`:20-37`): chunker ID, version, config JSON and its SHA-256; embedding profile, provider, model, dim; `distance = 'cosine'`; `embedding_key`; `corpus_sha256`; `unanchored_chunk_count`; `state in (building, ready, failed)`; `chunk_count`.
- `index_version_views` (`:38-44`): which views are in the index.
- `chunks` (`:45-57`): `ordinal, start_cp, end_cp, split_level, block_ids text[], text, text_sha256, embedding vector`. Check `char_length(text) = end_cp - start_cp`: PostgreSQL itself proves the stored text has the span length in code points.
- Trigger `chunks_validate` (`:59-68`): insert only while the version is `building`, and `vector_dims(embedding)` must equal the version's dimension.
- Trigger `index_versions_transition` (`:73-81`): only `building -> ready | failed`, and nothing else in the row may change.
- Migration 0007 later adds `parent_start_cp, parent_end_cp` with a containment check (`0007_chunk_parent_spans.py:12-18`), for C18.

### R02 dense retrieval
`DenseRetriever.retrieve` (`packages/indexing/src/rag_foundry_indexing/retrievers.py:40-76`):
1. Reject an empty query or one longer than 2000 characters.
2. The query embedder must have the same `embedding_key` as the index (`:47-48`). Same dimension is not enough: two models with 1024 dimensions are not compatible.
3. Embed the query with `input_type="query"`.
4. `IndexRepository.search` runs exact cosine in SQL:
```sql
-- packages/storage/src/rag_foundry_storage/sql/index_repository.py:1224-1227
SELECT c.*, c.embedding <=> CAST(:q AS vector) AS distance
FROM chunks c JOIN index_versions v ON v.id=c.index_version_id AND v.tenant_id=c.tenant_id AND v.project_id=c.project_id
WHERE c.tenant_id=:t AND c.project_id=:p AND c.index_version_id=:i AND v.state='ready'
ORDER BY c.embedding <=> CAST(:q AS vector), c.ordinal LIMIT :k
```
Scope filtering is inside the same query. Ties break by `ordinal`. Vectors are sent as text `'[x,...]'`, so no pgvector Python package is needed (ADR-0012 D7).
5. `score = 1 - distance`; one score component `cosine_similarity`.

There is no ANN index (no HNSW): ADR-0012 D6 chose exact search for an inspectable baseline. pgvector HNSW supports at most 2,000 dimensions, which matters later.

### R01 no retrieval
`NoRetrieval` (`retrievers.py:83-96`) returns `grounding="none"` with zero hits. No embedding call, no database call. It is the control: what does the model say with no documents?

### Tests and evidence
- `tests/chunking/test_recursive.py` (bounds, overlap, combining marks, ZWJ, CRLF, Arabic separators, seeded random).
- `tests/indexing/` and `-m db` repository tests.
- Live: bge-m3 via Ollama, English and Arabic facts rank 1 in top-5 (PROGRESS line 68). Offline tests use a test-only lexical embedder that is never registered (ADR-0012 D13).
- Inspection: `rag-foundry-index inspect` uses `IndexService.inspect_chunks` (`service.py:159-176`) to show each chunk with its anchors.

### Trade-offs
- Exact search is O(n) per query. Fine for a lab, slow for millions of chunks.
- C05 counts code points, not tokens. A 800-code-point Arabic chunk and English chunk have different token counts.
- Identical builds are not reused yet; the Ollama model digest is not recorded (ADR-0012 D8 known gap).

## 1.7 P3.5 Thin slice: grounded answer with citations and abstention

### Problem
Give an answer only when evidence supports it, show which evidence, and say "I don't know" in a typed way otherwise. Treat retrieved text as untrusted data (prompt injection).

### The request flow inside `AnswerService.answer` (`packages/answering/src/rag_foundry_answering/service.py:89-316`)
1. If an index is used and `min_score` is unset, fail with `abstention_threshold_unset` before retrieval (`:107-108`).
2. Retrieve.
3. Make a random 16-hex nonce that does not occur in the question or any hit text; try 8 times (`:115-121`).
4. Build `RunPins`: technique, index version, embedding key, chat profile, prompt template ID and SHA-256, `min_score`, `k`, settings hash (`:124-139`). The response says exactly what produced it.
5. R01 path: ungrounded prompt; status `ungrounded`, never cited (`:186-203`).
6. Gate (`gate.py:23-37`): no hits gives `no_evidence`; top hit under `min_score` gives `low_score`; else keep hits over `min_score`, capped by `max_evidence_chars` (default 12000) but always keep the first.
7. For every hit, compute anchors with `anchors_for_span` and record evidence marker `S{rank}` (`:226-238`).
8. If the gate did not pass, abstain with the reason (`:241-243`). No chat call is made. The test `test_threshold_error_precedes_retrieval_and_low_score_skips_chat` proves it.
9. Build the grounded request (`prompt.py:44-71`). System text comes from the prompt store. Evidence is wrapped:
```
<<<EVIDENCE S1 3f9c...>>>
...chunk text...
<<<END S1 3f9c...>>>
```
and the question is wrapped the same way. The template must contain `INSUFFICIENT_EVIDENCE` and `[S1]` and must not contain `<<<` or `>>>` (`prompt.py:19-25`).
10. Normalize `[S1 <nonce>]` to `[S1]` (ADR-0013 amendment, `citations.py:21-29`).
11. `check_answer` (`citations.py:47-58`): `length` finish gives `truncated`; the decline token gives `declined`; no markers or only markers gives `uncited`; a marker not in the used set gives `invalid`.
12. If the nonce still appears anywhere, abstain `invalid_citation` (`service.py:272-276`).
13. For each cited marker, resolve its anchors. Any non-exact gives `citation_unresolved` (`:297-307`).
14. Return `answered` with citations.

Abstention reasons are a closed list (`contracts/runs.py:27-34`): `no_evidence, low_score, model_declined, truncated_output, uncited_answer, invalid_citation, citation_unresolved`.

### The runner (`runner.py`)
`LocalRunner.run` (`runner.py:140-225`) checks technique (only R01 and R02, `:43, 115-124`), loads a ready index version, reads the settings snapshot and the active prompts in one read-only UoW, builds the model chain `Resilient(Budgeted(Recording(adapter)))` (`:47-67`), refuses non-local models (`:179-180`), picks the default `min_score` from settings by `provider/model/dim` (default `ollama/bge-m3/1024 = 0.45`, `runtime_settings.py:39`), and runs under a deadline. Budget is 0 USD with `2 * max_attempts` calls.

The HTTP route: `POST /api/v1/projects/{project_id}/runs` (`apps/api/src/rag_foundry_api/runs.py:11-19`). Body `RunRequest` (`contracts/runs.py:37-43`): `question, technique_id (default R02), index_version_id, k (default 5), min_score`.

### Worked example (illustrative, shape from tests)
Request: `{"question": "What does tea cost?", "index_version_id": "...", "k": 5}`.
- R02 returns 5 hits; top score 0.71 >= 0.45: gate passes.
- Model replies: `Tea costs five riyals [S1].`
- Check: marker S1 is known and used; anchors for S1 resolve exact.
- Response: `status: answered`, `citations: [{marker: S1, anchors: [ {block_id: b00001, text_range: 4..23, exact: "tea costs 5 riyals."} ]}]`.

Ask "Who won the 1998 chess cup?" on the same corpus: top score 0.30 < 0.45, so `abstained / low_score`, zero chat calls.

### Tests and evidence
- `tests/answering/test_answer_service.py`: bilingual exact citations with two model calls, low score skips chat, ungrounded never cites, scripted bad answers redacted, nonce normalized, unresolved anchor abstains, injection prompt delimits untrusted evidence.
- Fixture `tests/answering/qa_fixture.v1.json`: 10 cases (bilingual), chunk size 120, overlap 20, plus a canary string.
- Live: three runs on Ollama, each 7/7 answerable answered with exact citations, 3/3 abstained, no leak (PROGRESS lines 69, 352).

### Limits
- The citation check proves form and source position, not that the claim is true. Later (`citation_check="warn"`) adds lexical claim checks as warnings only.
- Only local models are allowed in this runner.

## 1.8 P3.6 Follow-up: adapter factories, runtime settings, prompt store

### Problem
Phase 3 hard-coded numbers and prompt text in Python. P3.6 (ADR-0014) moved them out while keeping safety.

### Runtime settings
`packages/domain/src/rag_foundry_domain/runtime_settings.py`:
- Strict, frozen models: `AnswerSettings` (max output tokens 512, temperature 0.0, max evidence chars 12000, `min_scores`) at `:31-48`; `RunSettings` (attempts, timeouts, deadline 300 s, max concurrent 1) at `:51-56`; `IndexingSettings` (embed batch 32, C05 size 800, overlap 100) at `:59-68`.
- `KEY_SCOPES` (`:85-100`) says which key can be overridden at which level. Example: `run.deadline_s` only globally; `answer.min_scores` at global, tenant and project; `run.max_concurrent` never.
- `_resolve` (`:129-160`) applies overrides in order global, tenant, project, then validates the whole section again. A bad combination fails as `invalid_value`.
- `RunSnapshot.sha256()` (`:117-126`) hashes the effective settings. The run pins this hash.

### Storage
- Migration 0005 `runtime_setting_overrides` (`0005_runtime_setting_overrides.py:32-54`): append-only rows with `level, tenant_id, project_id, key, value_json, version, created_by, reason`, CHECKs that tie level to scope columns, a size limit of 4096 bytes, and a trigger that blocks UPDATE and DELETE (`:55-63`).
- Migration 0004 `prompt_templates` and `prompt_activations` (`0004_prompt_templates.py:24-42`): templates are immutable, and the database checks `content_sha256 = sha256(system_text)`. Activations are an append-only log; the latest activation per purpose wins. Triggers block update, delete and truncate.
- Migration 0006 adds purposes `chunk-boundaries` and `propositions` and seeds templates for C16 and C17.

### Prompt store rule
ADR-0014 D11: the store supplies only the system text. Delimiters, nonce rules, decline token and marker grammar stay in code (`prompt.py:1-5`). If the store fails, the run fails with 503 or 500 and zero model calls; there is no fallback to code text (PROGRESS line 343).

### Adapter factories
`packages/providers/src/rag_foundry_providers/factories.py` registers builders per adapter; the runner asks the registry to build the chat and embedding adapters for a profile and endpoint, so no vendor SDK is imported in the answer code.

## 1.9 P3.7 Follow-up: unit of work and FastAPI lifespan

### Problem
Repositories each opened their own sessions. That made transactions unclear and allowed long transactions around network calls. ADR-0015 fixed the layering.

### The rules (`packages/domain/src/rag_foundry_domain/uow.py:1-5`)
- One UoW per task, never shared, never nested.
- Exit without commit rolls back.
- In a read-only UoW, `commit()` and every write method raise.
- No model call or object-store I/O while a UoW is open.

You can see the last rule in every service: `IntakeService` streams bytes with no UoW open; `ExtractionService` reads the view in a read-only UoW, closes it, then reads bytes; `IndexService` commits `building`, then embeds, then opens short write UoWs per batch.

### SQL implementation (`packages/storage/src/rag_foundry_storage/sql/uow.py`)
- `__aenter__` (`:51-72`) records the owner task, opens one session, marks it read-only if needed, and builds all repositories on that one session.
- `_check_owner` (`:47-49`) raises if another asyncio task touches it.
- `commit` (`:132-142`) maps database errors to `store_unavailable` or `commit_failed` with no SQL detail.
- `__aexit__` (`:149-159`) rolls back if not committed and always closes.

`WRITE_METHODS` (`uow.py:20-46`) lists the write methods per repository, so tests and the in-memory fake can enforce read-only mode.

### Lifecycle
`Database` and `open_database` (`database.py:16-40`) own the engine. The FastAPI app opens the container in a `lifespan` context and disposes it at shutdown (`apps/api/src/rag_foundry_api/main.py:52-65`). On Windows, `run_db_main` uses a selector event loop because psycopg async cannot use the Proactor loop (`database.py:43-45`).

### Evidence
`tasks.py check` 1770 passed; `-m db` 67 passed, 3 skipped; live answer run passed 2026-12-07 (PROGRESS line 112, 133).

## 1.10 End-to-end request flow recap (narration-ready)

1. Upload: bytes are checked while streaming, hashed, stored once, versioned once.
2. Extract: canonical text, blocks and a map back to the source are stored as an immutable view.
3. Index: C05 cuts the canonical text; each chunk keeps its code-point span and block IDs; vectors go to pgvector; the version becomes ready.
4. Ask: `POST /runs` embeds the question with the same embedding key, finds the top k by exact cosine inside your scope, gates by score, and sends delimited evidence to the local model.
5. Check: markers must be valid, and every cited chunk must resolve to an exact quote in the source. Otherwise you get a typed abstention.

---

# Part 2. Phase 4: the chunking curriculum

## 2.1 Goal

Phase 4 turns chunking into a lab. Every chunker is a plugin keyed by a catalogue ID, works on the same `ChunkInput` (canonical text plus blocks), and returns spans in code points. Because spans are offsets, every chunk from every strategy can be shown on the same source and anchored the same way. Families:

- P4.1 fixed size: C01 characters, C02 words, C03 tokens, C04 sliding windows.
- P4.2 text boundaries: C06 sentences, C07 paragraphs, C21 multilingual boundaries.
- P4.3 structure aware: C08 Markdown sections, C09 HTML structure, C10 JSON, C12 tables, C13 code separators, C14 Python AST. C11 layout stays `planned`.
- P4.4 model based: C15 embedding semantic boundaries, C16 LLM-selected boundaries, C17 propositions, C19 adaptive segmentation (a rule-based router).
- P4.5 hierarchy and comparison: C18 parent-child, a source-span comparison report, a portable source bundle.

Roadmap done criteria (`docs/plan/ROADMAP.md:51-55`): offset and overlap tests; Arabic punctuation and mixed script tested; tables keep headers and lineage; oversized blocks flagged, not dropped; LLM boundaries validated against source offsets with no invented text; comparison by source-span relevance; bundle round trip preserves anchors.

## 2.2 The shared contract

`packages/techniques/src/rag_foundry_techniques/kinds.py`:
- `TextBlock` (`:13-36`): `block_id, start, end, kind, section_path, heading_level, page_index`.
- `ChunkInput` (`:39-56`): `text` (non-empty) and blocks that must be ascending and inside the text.
- `ChunkSpan` (`:59-71`): `start, end, split_level` (0 to 63), with `end > start`.
- `ParentedSpan` (`:74-84`): adds `parent_start, parent_end`; the parent must contain the child.

Plugins register in `register_builtin_plugins` (`packages/chunking/src/rag_foundry_chunking/__init__.py:63-82`). Each has a `PluginManifest` with `technique_id`, `version`, `fidelity` (FAITHFUL or ADAPTATION) and a pydantic `config_model` with `extra="forbid"`, so a typo in a config key is an error, not a silent default.

`split_level` is a teaching signal. 0 means "cut at the most natural boundary for this chunker". Higher numbers mean "the text was too long, so I had to fall back to smaller units". It is stored in `chunks.split_level`.

## 2.3 The flow in numbered steps

1. Pick a view (canonical text plus blocks) and a chunker ID plus config.
2. The registry validates the config and builds the plugin.
3. Deterministic chunkers call `chunk(doc)`. Structure-aware ones also offer `chunk_structured(doc)` with paths, context spans and flags. Model-based ones refuse `chunk()` and need `chunk_with_models(doc, ctx)` with model ports, a prompt and a cache.
4. Spans come back in code points, sorted.
5. For an index: spans become chunk rows with block IDs (and parent spans for C18).
6. For learning: the `/chunking` playground (P9.2) shows strategies side by side, and the P4.5 report compares how well each strategy covers known relevant source spans.
7. For portability: a source bundle exports canonical text, blocks and anchors; it imports in another scope and resolves every anchor without the original store.

```mermaid
flowchart LR
  V[Extraction view: canonical text + blocks] --> CI[ChunkInput]
  CI --> F[P4.1 C01-C04: units + pack_windows]
  CI --> B[P4.2 C06 C07 C21: sentence, paragraph, script units + pack]
  CI --> S[P4.3 C08 C09 C10 C12 C13 C14: StructuredChunk]
  CI --> M[P4.4 C15 C16 C17: model ports + SegmentationCache]
  CI --> A[C19 rules router to C02 C05 C06 C07 C21]
  CI --> H[P4.5 C18: parents + children]
  F --> SP[ChunkSpan start, end, split_level]
  B --> SP
  S --> SP
  M --> SP
  A --> SP
  H --> SP
  SP --> IX[IndexService: chunks rows + anchors]
  SP --> CMP[Span comparison report]
  V --> BUN[Source bundle export and import]
```

## 2.4 Shared building blocks

### Units and hard-cut safety
- `char_units` (`_units.py:11-23`): a unit never starts on a combining mark, a ZWJ, a variation selector, or the LF of a CRLF. So C01 never separates `ب` from its `َ`.
- `word_units` (`_units.py:26-38`): maximal runs of non-whitespace.
- `LabRegexTokenizer` (`_units.py:47-78`), name `lab-regex-v1`: letters plus marks form one token; digits are grouped in threes; every other non-space character is one token. It is an offline stand-in, not a model tokenizer.
- `boundaries._unsafe` and `safe_cut_ranges` (`boundaries.py:101-137`): a hard cut never lands before a combining mark, right after a ZWJ, before an emoji skin-tone modifier, inside a flag pair (regional indicators are counted in pairs), or between CR and LF.

### Two packers
- `pack_windows` (`_windows.py:10-73`) for fixed and sliding windows: greedy windows by weight. Overlap is made by walking forward from the window start while the remaining suffix weight is above `overlap` (`:48-55`). A progress guard makes every new window move forward in offsets (`:55-70`).
- `pack` (`boundaries.py:140-176`) for boundary units `(start, end, level)`: add units while `unit_end - chunk_start <= size`. Overlap carries up to `overlap_units` previous units, but only units at or below `overlap_level` (so you overlap whole sentences, not word fragments). It drops carried units that would not fit or would not move the start forward (`:155-161`).

## 2.5 P4.1 Fixed-size family

### C01 fixed characters (`fixed.py:33-47`)
- Problem: the simplest baseline. Every chunk has at most `chunk_size` code points (default 800).
- Algorithm: `char_units`, weight = unit length in code points, `pack_windows` with overlap 0, trim whitespace.
- Fidelity: FAITHFUL.
- When it loses: it cuts words and sentences anywhere. A fact on a boundary is split in two.

### C02 fixed words (`fixed.py:50-64`)
- Units are whitespace words, weight 1, `words_per_chunk` default 150.
- When it loses: Arabic clitics and long compounds count as one word; punctuation travels with words; the character size of a chunk varies a lot.

### C03 fixed tokens (`fixed.py:67-82`)
- Units come from the `Tokenizer` port; default `lab-regex-v1`; `tokens_per_chunk` default 256. A real tokenizer can be injected, but PROGRESS says C03 uses `lab-regex-v1` "until a real model tokenizer is approved" (line 70). Fidelity: ADAPTATION.
- Real output: `"الكتاب 2024 costs $15."` gives tokens `['الكتاب', '202', '4', 'costs', '$', '15', '.']`. Digits group in threes, so the year splits as `202` + `4`. This is a lab rule, not how real BPE tokenizers split numbers.
- When it loses: counts do not match any real model, so "256 tokens" is a lab unit, not a context budget.

### C04 sliding windows (`sliding.py:15-57`)
- Problem: a fact on a cut is lost by C01 to C03. Overlap repeats the edge, so the fact is whole in at least one window.
- Config: `unit` chars, words or tokens; `window_size` 200; `overlap` 50; overlap at most half the window (`:23-29`). Whitespace is not trimmed (`trim_whitespace=False`, `:55-57`).
- Algorithm: the same `pack_windows`, with overlap > 0. The next window starts at the first unit whose suffix weight to the window end is at most `overlap`.
- `window_stats` (`:69-82`) shows the storage cost: stored code points, unique code points (union of intervals), duplicated, and the ratio.
- Real output: `"one two three four five six seven eight nine ten"`, words, window 4, overlap 2:
```
0..18  'one two three four'
8..27  'three four five six'
19..39 'five six seven eight'
28..48 'seven eight nine ten'
WindowStats(chunks=4, stored=77, unique=48, duplicated=29, ratio=1.60)
```
Each window repeats the last two words of the previous one. You pay 60% more storage and embedding for that safety.
- Test: `test_sliding_preserves_boundary_fact_that_fixed_words_splits`.
- When it loses: duplicates crowd top-k (the same sentence in two hits); cost grows with overlap.

### Tests for P4.1
`tests/chunking/test_fixed.py` (coverage, sorted, deterministic, grapheme boundaries, injected tokenizer) and `tests/chunking/test_sliding.py` (exact offsets, Arabic word punctuation and combining boundaries, seeded random properties, windows always advance). Lessons: `docs/techniques/lessons/C01-fixed-characters.md` to `C04-overlap-sliding-windows.md`. PROGRESS: C01-C04 registered with offset and overlap tests including Arabic NFC.

## 2.6 P4.2 Text-boundary family

### Sentence detection (shared)
`sentence_ranges` (`boundaries.py:22-80`):
1. A blank line (newline, optional spaces, newline) always ends a sentence.
2. Terminators are `.`, `!`, `?`, `؟` (U+061F), `۔` (U+06D4) and `…` (`:7`). A run like `?!` counts as one end.
3. Closers right after the run (`"`, `'`, `)`, `]`, `}`, `»`, curly quotes) stay with the sentence.
4. If the next character is not whitespace, it is not an end (so `3.14` and `example.com` stay whole).
5. For a single `.`, check exceptions: the word before is in the abbreviation list (`mr mrs ms dr prof sr jr st vs e.g i.e fig no approx dept`), or the word before is a single letter, or the next word starts lowercase (`:57-73`).
6. Each sentence is trimmed of whitespace.

Real output, Arabic and English mixed: `"ذهب د. أحمد إلى السوق؟ نعم، ذهب. Mr. Smith came too! Then he left."`:
```
0..22  ذهب د. أحمد إلى السوق؟
23..32 نعم، ذهب.
33..52 Mr. Smith came too!
53..66 Then he left.
```
`د.` (short for "doctor") did not end the sentence because `د` is a single letter. `Mr.` is in the list. The Arabic question mark `؟` ended the first sentence.

### C06 sentence chunker (`sentence.py:34-50`)
- Units: `build_units` (`model_based.py:168-179`): each sentence that fits is level 0; a too-long sentence becomes words (level 1); a too-long word becomes safe hard cuts (level 2).
- `pack` with `overlap_sentences` (0 to 3, default 0). Size default 800.
- When it loses: the abbreviation list is English; the lowercase rule does not help Arabic (no case), so an Arabic abbreviation longer than one letter can end a sentence. Long legal sentences fall back to word packing.

### C07 paragraph packing (`paragraph.py:59-98`)
- Units: paragraphs. With `use_blocks=True`, blank-line splitting runs inside each extraction block, so a paragraph never crosses a block (`paragraph_ranges`, `:45-56`).
- Oversized paragraph: `overflow="sentences"` uses sentences (level 1), then words (2), then hard cuts (3); `overflow="hard_cut"` cuts directly (level 3) (`:74-96`).
- Pack with `overlap_paragraphs` (0 to 2). Default size 1200.
- When it loses: tiny paragraphs (headings, list items) are packed with neighbours about something else; giant ones fall into the sentence path anyway.

### C21 multilingual boundaries (`multilingual.py:123-158`)
- Problem: Arabic and English in one line, with bidi controls, harakat and tatweel. A naive cut can split a word from its marks or break a bidi isolate.
- Unit ladder, each level used only when the previous unit is too big:
  - level 0 sentences (same `sentence_ranges`);
  - level 1 clauses: cut after `،`, `؛`, `,`, `;`, `:` when followed by a space (`_clause_ranges`, `:61-76`);
  - level 2 words;
  - level 3 script runs inside one token: cut where the script changes between Arabic and Latin letters, skipping non-letters; opening bidi controls move with the next run, closing controls with the previous run (`_script_ranges`, `:79-100`);
  - level 4 safe cuts that also never cut right after an opening bidi control or right before a closing one (`_safe_bidi_cuts`, `:103-120`).
- `script_of` (`:26-38`) uses Unicode blocks (Arabic, Supplement, Extended-A, presentation forms) and Latin ranges; tatweel, ZWJ and ZWNJ count as "other".
- Real output: the single token `نظامRAGالجديد` splits into script runs `['نظام', 'RAG', 'الجديد']`.
- `normalize_with_map` (`:161-174`) is a small view used by C17 and the comparison report. It drops bidi controls, tatweel and harakat (including Quranic marks U+06D6-06ED), folds alef forms, and returns, for each kept character, its source offset.
- Tests: `tests/chunking/test_multilingual.py` (`test_long_mixed_token_cuts_only_between_scripts`, `test_bidi_controls_stay_inside_token_chunk`, `test_arabic_indic_decimal_and_nfc_codepoint_offsets`, `test_hard_cut_keeps_harakat_and_zwj_with_base`).
- When it loses: Persian, Urdu and other scripts are "other" letters; script cuts only matter inside a single huge token, which is rare outside code or URLs.

PROGRESS P4.2: `tasks.py check` exit 0, 1795 passed, 68 skipped.

## 2.7 P4.3 Structure-aware family

### The structured result
Structure chunkers return `StructuredChunk` (`structure.py:57-94`): `start, end, split_level, kind (section, table, text, code, json), path, context, block_ids, attrs, flags`.
- `context` is a tuple of earlier source spans (heading lines, table headers, declarations, JSON keys) that explain the chunk. They are not copied into the chunk; `render()` puts them in front when you need text (`structure.py:120-121`). The chunk span stays a true source span.
- `flags`: `oversized` (a unit bigger than `chunk_size`), `split_part` (a piece of such a unit), `unparsed` (fallback after a parse error).
- `pack_units` (`structure.py:146-169`) packs whole units. An oversized unit is either kept whole and flagged `oversized`, or split by lines, words and safe cuts and flagged `oversized` + `split_part`. Nothing is dropped. This is the roadmap rule "oversized blocks flagged, not dropped".

### C08 Markdown sections (`markdown.py:40-171`)
1. Scan lines. Fenced code (``` or ~~~) is found first, so `# comment` inside code is not a heading (`:46-66`).
2. ATX headings up to `max_heading_level` start sections (`:67-72`).
3. A section runs from its heading to the next heading. A stack of ancestors gives the `path` (titles) and `context` (ancestor heading lines) (`:74-88`).
4. A heading-only section followed by a deeper child is merged into the child's first chunk if it fits (`:99-132`).
5. A section that fits is one chunk. Otherwise paragraphs and whole fences become units and go through `pack_units`; later pieces get the section heading as context (`:140-166`).
- When it loses: setext headings (`===` underline) are not detected; a document without headings is one section split by paragraphs.

### C09 HTML structure (`html_structure.py:44-153`)
- Needs extraction blocks with kinds (from the HTML extractor). Without them: `missing_structure`.
- Boilerplate: non-heading blocks up to `boilerplate_max_chars` (120) whose whitespace-normalized text repeats at least `boilerplate_min_repeats` (2) times are suppressed after the first copy and reported in `skipped` with reason `repeated_boilerplate` and the block ID (`:49-75`). Example: a nav menu in header and footer.
- Grouping: a new group starts at each heading or when the section path changes; each group is packed; context is the chain of ancestor headings found by path and offset (`:90-151`).
- Each chunk records its `block_ids`.
- When it loses: boilerplate that appears once stays; a short repeated sentence that is real content (a repeated warning) is suppressed after its first copy.

### C10 JSON structure (`json_structure.py:159-251`)
- Parses JSON with offsets using Python's `JSONDecoder`, with a `max_depth` (64) guard, and rejects `NaN`/`Infinity` (`:46-47`).
- A container bigger than `chunk_size` is split into its members (objects) or elements (arrays). Small siblings are packed together. Attributes: `container_path`, `first_key/last_key` or `first_index/last_index`; the `path` looks like `$['users'][3]`.
- Context: the key tokens of ancestor containers, through the colon (`key_context`, `:167-171`). If the key tokens of a split member do not fit with its first child, they become a small `part=keys` chunk (`:173-191`).
- `json_path_at(text, result, offset)` returns the path at a source offset.
- When it loses: a huge string value is still one unit (flagged and split by lines); JSON Lines files are not one JSON value.

### C12 tables (`tables.py:77-209`)
- Problem: a table split by size loses its header, so row 30 is just numbers. C12 keeps the header and the row numbers.
- Detection (`_find_tables`, `:89-121`): a pipe table is a line with `|`, then a delimiter like `|---|:--:|` with the same number of cells, then at least one body row. A TSV table is two or more lines with the same number of tabs after left-strip (so tab-indented code is not a table).
- Cells (`_cells`, `:50-70`): split on unescaped `|` (or tabs). An empty cell is `(x, x)`, so column numbers stay true.
- Rows are grouped up to `rows_per_chunk` (20) and `chunk_size` (`:147-152`). The first group's span starts at the header line. Later groups carry the header and delimiter as `table_header` context (`:189-199`). Attributes: `columns, format, table_index, table_start, row_first, row_last`.
- A single row bigger than `chunk_size` gets a separate `part=header` chunk and flagged pieces (`:158-188`).
- `table_cells(text, chunk)` (`:212-238`) labels every body cell with row number, column number, row label (first cell) and column label (header cell), all as source offsets.
- Real output, pipe table with 3 rows, `chunk_size=32, rows_per_chunk=2`:
```
chunk 1 rendered: '| City | Pop |\n|---|---|\n| Cairo | 10 |\n| Riyadh | 7 |'  row_first=1 row_last=2
chunk 2 rendered: '| City | Pop |\n|---|---|\n| Doha | 2 |'                     row_first=3 row_last=3
cells of chunk 2: row 3 col 1 'Doha' (row 'Doha', column 'City'); row 3 col 2 '2' (row 'Doha', column 'Pop')
```
Chunk 2's stored span is only `| Doha | 2 |`; the header comes from context at render time.
- Tests: `tests/chunking/test_tables.py::test_pipe_table_row_groups_keep_header_and_lineage`, `test_empty_cell_keeps_true_column_positions`, `test_escaped_pipe_stays_inside_a_cell`, `test_oversized_single_row_keep_and_split`, and a one-million-code-point table run.
- When it loses: HTML tables are not handled by C12; merged cells and multi-line cells are not understood.

### C13 code separators (`code.py:71-163`)
- Languages: python, javascript, typescript, java, go, rust (`code.py:24-28`).
- Per language, declaration regexes, highest level first. For Python: top-level `class`/`def`/`async def`, then indented `def` (`_PATTERNS`, `:39-46`).
- `emit_region` (`:97-123`): cut before each declaration line of the current level, moving the cut up over decorators and comment lines directly above (`_line_start`, `:54-66`). Units still too big are cut again at the next level; the rest are packed.
- No parser; pure text.
- When it loses: a regex can match `def` inside a multi-line string; other languages are rejected by the config.

### C14 Python AST (`code.py:221-325`)
- Python only; other languages raise `unsupported_language`.
- `ast.parse`. On a syntax error: raise (default), or fall back to C13 and flag every chunk `unparsed` (`:237-249`).
- `walk` (`:267-316`) tiles the region: text between statements (comments, blank lines) joins the next statement, trailing text joins the last, so nothing is lost. A function or class bigger than `chunk_size` is split: its header (signature and docstring) is one chunk, and its body is walked again with the declaration line as `declaration` context. Attributes: `node_type`, `qualname` like `Outer.method`.
- Fidelity: FAITHFUL.
- When it loses: Python only; one huge statement (a giant dict literal) can only be packed and flagged.

### C11 page and layout blocks: honestly planned
C11 has no code. `config/techniques.json` (entry starting at line 245) has `status: planned` with this note: character geometry now exists (ADR-0031), but layout blocks, reading order, columns and captions are still missing, so a chunker now "would still be a page-boundary chunker under a layout name". The P4.3-03 spec made this call (`docs/tasks/P4.3-03-html-structure-and-c11.md:44-45`). The `/chunking` playground excludes C11. PROGRESS lists the open need: layout blocks, a reading-order ADR and captions (line 12). In the catalogue count, C11 is the 1 `planned` entry out of 72 (PROGRESS line 7).

PROGRESS P4.3: done (C11 left planned); oversized units flagged, never dropped, in all six chunkers' tests; branch check 1873 passed, 68 skipped.

## 2.8 P4.4 Model-based family

### Shared machinery (`model_based.py`)
- These chunkers are async only: `chunk()` raises `TechniqueUnavailableError` ("needs model ports", `model_based.py:203-204`). You call `chunk_with_models(doc, ModelChunkContext(cache, chat, embedder, prompt, sample))`.
- Models come only through provider ports (`ChatModel`, `EmbeddingModel`), never a vendor SDK.
- Cache key (`segmentation_cache_key`, `:111-135`): SHA-256 of canonical JSON with technique ID, plugin version, SHA-256 of the config, SHA-256 of the text, provider, model, profile ID, prompt ID, prompt SHA-256 and `sample`. Change any one and it is a new entry. `sample` lets you rerun the same input on purpose to see model variance.
- The cache stores raw model answers (or distances), not accepted spans. Validation runs again on every cache hit, so a cached bad answer is still rejected. An entry with the wrong shape is ignored and recomputed (`details.cache_invalid = True`).
- `InMemorySegmentationCache` (`:83-104`) is an LRU with hit and miss counters.
- `ModelChunkReport` (`:40-56`): cache key, cache hit, model calls, usage per call (cost), rejections with reason codes, fallback calls, model profile, prompt ID and hash.
- `make_nonce` (`:154-161`) derives a 16-hex nonce from the text hash that is not in the text; `render_units` (`:164-165`) wraps each unit as `<<<UNIT n nonce>>> ... <<<END UNIT n nonce>>>`. Source text is untrusted data.
- `segments_to_spans` (`:182-200`) turns accepted "break after unit i" decisions into spans and still packs each segment to `chunk_size`, so a model can never make a chunk bigger than the limit.

### C15 embedding semantic boundaries (`semantic.py:45-161`)
- Problem: cut where the topic changes, not where the size runs out.
- Algorithm:
  1. Units = `build_units`. More than `max_units` (5000) fails before any call.
  2. For each unit i, embed the window of units `i - buffer_size .. i + buffer_size` (`:107-114`), in batches of `embed_batch_size`.
  3. Distance between neighbours = `1 - cosine`, clamped to 0..2 (`:126-131`).
  4. Threshold: `percentile` (default 90th, linear interpolation), `std_dev` (mean + a * std), or `absolute` (`:133-146`).
  5. Break after every unit whose distance is above the threshold; then `segments_to_spans`.
  6. Cache the distances (not the vectors).
- Real output with the test suite's scripted embedder (scores "cat" words and "market" words): text `"Cats sleep a lot every day. A kitten plays with yarn. The stock market fell today. Shares of banks dropped sharply."`, `buffer_size=0`, 50th percentile:
```
distances [0.003, 0.924, 0.0]   threshold 0.003
spans: 'Cats sleep a lot every day. A kitten plays with yarn.' | 'The stock market fell today. Shares of banks dropped sharply.'
```
- When it loses: a percentile threshold always produces breaks, even in a one-topic document; with a real model, distances depend on the model and the language.

### C16 LLM-selected boundaries (`llm_boundaries.py:63-241`)
- Problem: let a model choose topic boundaries, but never let it invent text or offsets.
- Algorithm:
  1. Check model kind (chat) and prompt purpose `chunk-boundaries`; validate the stored template (`:79-90`).
  2. Units = `build_units`. Windows of `max_units_per_call` (60) units; more than `max_calls` windows fails before any call (`:93-99`).
  3. For each window, send numbered units inside nonce delimiters and ask for `{"breaks": [{"unit": n, "starts_with": "..."}]}` (`BREAKS_SCHEMA`, `:34-49`). If the profile supports structured output, the schema is sent too (`:156`).
  4. Validate the window: finish `length` gives `truncated`; unparsable JSON gives `invalid_json`; wrong keys give `invalid_shape`. A bad window contributes no breaks (fallback), or raises if `on_invalid="fail"` (`:176-189`).
  5. Validate each break (`:190-219`): exactly two keys; `unit` an integer inside the window and not its first unit; strictly ascending; `starts_with` a non-empty string of at most 200 chars; after NFC and strip, at least `min_quote_chars` (12) or the whole unit; and the unit's real text must start with it. Reasons: `invalid_item, invalid_unit, out_of_range, not_ascending, invalid_quote, quote_too_short, quote_mismatch`.
  6. An accepted break at unit u means "break after unit u - 1". The break offset is the unit's real start in the source, never a number from the model.
- Real output (scripted model). Units 0 to 3 are the four sentences above. The model returns two breaks: unit 2 with `"The stock market"` and unit 3 with `"Bank shares rose"`:
```
accepted break_units [2], break_offsets [54]
rejected: quote_mismatch {'unit': 3, 'starts_with': 'Bank shares rose'}
spans: 'Cats sleep ... yarn.' | 'The stock market fell today. Shares of banks dropped sharply.'
second run with the same cache: cache_hit True, model_calls 0
```
The invented quote is rejected and reported; the source text decides.
- `boundary_agreement(a, b)` (`:244-247`) is the Jaccard overlap of two break sets, to compare samples or models.
- When it loses: cost and latency per window; boundaries can differ between runs; a model that quotes the right text for a bad boundary is accepted (the check proves location, not judgement).

### C17 propositions (`propositions.py:149-346`)
- Problem: retrieve one fact per unit (the Dense X Retrieval idea). But generated text can be wrong.
- Algorithm:
  1. Pack sentence units into passages of `passage_size` (1200); one call per passage; more than `max_calls` fails first (`:178-180`).
  2. Ask for `{"propositions": [{"text": ..., "quotes": [...]}]}`, 1 to 5 quotes each.
  3. Every quote (NFC, stripped) must be at least `min_quote_chars` (8) and occur exactly in the passage (`passage.find`), else `quote_too_short` / `quote_not_found` (`:276-285`).
  4. Lexical checks on a normalized view (`normalize_with_map`, NFC, casefold) (`:286-313`):
     - a number in the proposition that is not a passage token: `unsupported_number`;
     - a negation cue (not, no, never, without, لا, لم, لن, ليس, غير, بدون ...) in the quoted span but not in the proposition: `negation_dropped`; the reverse: `negation_added`;
     - more than `max_unsupported_ratio` (0.2) of content words missing from the passage: `unsupported_claim` (the Arabic article `ال` is tolerated);
     - a condition cue (if, unless, only, اذا, لو, بشرط, الا) in the span but not in the proposition: `condition_dropped`.
  5. Accepted propositions become `PropositionRecord(generated=True, start, end, quotes)`. The chunk spans are the distinct source spans from first quote to last quote (`:326-327`). Generated text is never chunk text and never evidence.
- Lesson example (`docs/techniques/lessons/C17-propositions.md`, scripted model): "The city library does not open on Sundays." is accepted with source span "It does not open on Sundays"; "The city library opens on Sundays." is rejected `negation_dropped`; "The library has a cafe." is rejected `quote_not_found`; "The reading room has 12 big desks." is rejected `unsupported_number`, a false reject because the source says "twelve".
- A rejected window gives no propositions for that passage and is listed in `fallback_calls`.
- When it loses: no entailment model, so paraphrases and number words fail, and some wrong claims pass. In the live smoke on 2026-12-07 the model translated Arabic sentences to English, and they were rejected as `unsupported_claim` (PROGRESS line 133). Indexing propositions is not wired yet (lesson, "Limitations").

### C19 adaptive segmentation (`adaptive.py:134-205`)
- Important: C19 sits in the P4.4 family, but it calls no model. Its router is `Literal["rules"]` (`:44`).
- Algorithm:
  1. Regions = paragraphs (inside blocks if `use_blocks`). Neighbouring regions of the same kind merge (`:147-156`).
  2. `classify` (`:81-117`) computes features: share of list lines (including Arabic-Indic numbering like `١.`), table lines (two or more `|` or tabs), code-like lines (indent, `{`, `}`, `;`, fences), Arabic letter share, Latin letter share. Rules in order: table, code, list, mixed script (both shares at least `mixed_min_share`, 0.2), else prose.
  3. Default policies (`:27-33`): prose to C06, mixed script to C21, list to C07, table to C07, code to C05.
  4. Run the policy chunker on the region alone and shift offsets back. If it fails or returns out-of-range spans, use `fallback_policy` (C05) and record `failed` and the error (`:171-181`).
  5. Return spans plus one `RegionDecision` per region (kind, policy, reason, features, chunk count).
- `compare_with_fixed` (`:208-222`) counts how many fixed-policy chunks cross region boundaries.
- When it loses: rules are simple thresholds; a prose paragraph with many semicolons can look like code.

### Prompts, cost and live evidence
Prompts for C16 and C17 come from the prompt store (migration 0006 adds the `chunk-boundaries` and `propositions` purposes and seeds templates). Usage and cost per call are in the report. Live smoke: `RAG_LIVE_OLLAMA=1 uv run pytest tests/live/test_model_chunkers_live.py -m live` failed twice on cold-model timeouts, then 1 passed in 24.31 s with warm models (PROGRESS line 133). Offline tests use scripted models (`tests/chunking/_scripted_models.py`).

Tests: `tests/chunking/test_semantic.py`, `test_llm_boundaries.py` (window and item rejections, Arabic NFC quotes, injection rendering, every cache key dimension, malformed cache recompute, cost sums, sample variability), `test_propositions.py`, `test_adaptive.py`, `test_model_based.py`. PROGRESS P4.4: `tasks.py check` 1901 passed, 70 skipped.

## 2.9 P4.5 Hierarchy, comparison and the portable bundle

### C18 parent-child (`hierarchy.py:108-195`)
- Problem: small chunks match precisely; big chunks give the model enough context. C18 indexes small children and remembers their big parent.
- Algorithm (`chunk_hierarchy`, `:120-179`):
  1. Units = paragraphs inside blocks.
  2. If `respect_sections`, group units by the block's `section_path`, so a parent never crosses sections.
  3. Pack each group into parents of `parent_size` (2000) with `pack_units` (oversized flagged).
  4. `parent_id = "par_" + sha256(["c18-parent-v1", start, end, sha256(parent text)])[:24]` (`:102-105`). It depends only on the parent's own span and text, so editing the last section keeps earlier parent IDs (test `test_last_section_edit_preserves_earlier_parent_ids`).
  5. Inside each parent, children are sentences (then words, then safe cuts) packed to `child_size` (400).
- `chunk_with_parents` (`:184-195`) returns `ParentedSpan`s. `IndexService.build` detects a `ParentLinkedChunker` and stores `parent_start_cp, parent_end_cp` per chunk (`service.py:82-88`); migration 0007 adds the columns with the check `parent_start_cp <= start_cp < end_cp <= parent_end_cp` (`0007_chunk_parent_spans.py:12-18`). Inspection also returns `parent_anchors` (`service.py:171-174`).
- Real output: `"# A\n\nFirst para sentence one. Sentence two here.\n\nSecond para is here."`, parent 200, child 50: one parent `0..70`; children `0..48` (heading plus two sentences) and `50..70`.
- When it loses: parents are fixed at build time; if the answer needs two parents, expansion does not help. Expansion itself (R22 parent document, R25 auto-merging) belongs to a later phase.

### Span comparison report (`comparison.py`)
- Problem: compare chunkers without an LLM judge, by asking "does a chunk cover the source span that answers the question?"
- Fixture `tests/fixtures/span_relevance/v1/`: Markdown docs, `cases.json` (query plus relevant quotes with an occurrence number), `chunkers.json` (contenders). Quotes are located by exact search; a missing occurrence is an error (`load_span_fixture`, `:50-70`).
- `span_metrics` (`:73-86`): best coverage (overlap / span length), best precision (overlap / chunk length), contained (one chunk holds the whole span), pieces.
- `LexicalOverlapRanker` (`:88-103`): score = shared normalized tokens / sqrt(chunk token count). It is lexical overlap and explicitly not BM25 (module docstring, `:1`). It uses `normalize_with_map`, so harakat and alef forms do not block matches.
- Ranked metrics: span recall at k = 1, 3, 5 (union coverage >= 0.8), hit@k, MRR, context characters.
- Model chunkers show `requires_models` with no numbers.
- Evidence file: `docs/evidence/P4.5/span_comparison.md`. Examples (offline, small n: 4 Arabic, 5 English, 4 mixed cases):
  - C05 400 chars, ar: span_recall@1 = 0.0, span_recall@5 = 1.0.
  - C07 paragraphs at 1600, ar: span_recall@1 = 1.0, but context_chars@1 = 1534.
  - C18 parent 1600 child 400 plus parent expansion, en: span_recall@1 = 1.0, context_chars@1 = 1437.
  These show the trade-off: bigger context finds the span more often, but costs more characters. They are not benchmarks.

### Portable source bundle v1 (`packages/ingestion/src/rag_foundry_ingestion/bundle.py`)
- Problem: a consumer app must resolve our anchors without our database or object store. Public contracts are versioned JSON; anchors belong to extraction versions, not chunk IDs (`.claude/rules/70-reuse-contracts.md`).
- Content (`bundle.py:1-8`): canonical text per view (`text/<view_id>.txt`), a documents JSON, a structure JSONL (blocks), an anchors JSONL, and a manifest. It never carries tenant or project IDs, originals, signed URLs, chunk IDs or index IDs. Originals and page renders are listed as `omitted`.
- Export (`BundleExportService.export`, `:150-243`):
  1. Load views in scope (a view from another tenant fails before any payload read).
  2. Every anchor must be proven (`_anchor_is_proven`, `:99-107`): it names this view, its ID equals the ID recomputed from its own fields, and it resolves `exact`.
  3. Write files, list each asset with size and SHA-256, and compute `bundle_id = "bun_" + sha256(namespace, sorted views, sorted anchor IDs)[:32]`.
- Import (`import_bundle`, `:342-424`): checks limits and names; every file must be listed; sizes and hashes must match; documents must match manifest views; texts must match `char_count` and hash; blocks must be ordered and inside the text; every anchor must be proven again. Nothing is partly imported.
- `LocalBundleCatalog` (`:427-470`) keys bundles by `(scope, bundle_id)`. A scope only sees its own bundles. Resolution uses the same `resolve_anchor` as the server.
- `write_bundle_dir` (`:472-501`) writes to a temp dir, re-imports it as a self-check, then renames into place; an existing target is refused.
- SHA-256 detects accidents, not attacks: the bundle is not signed (`bundle.py:7`).
- Tests: `tests/ingestion/test_source_bundle.py::test_round_trip_resolves_every_anchor_in_another_scope_without_the_original_store`, plus tamper, limits, crafted JSON and junction tests. CLI: `rag-foundry-bundle`.

PROGRESS P4.5: done; the bundle round trip resolves every anchor in another scope; `tasks.py check` 2010 passed, 70 skipped.

## 2.10 Choosing a chunker: when each one loses

| ID | Unit | Wins when | Loses when |
|---|---|---|---|
| C01 | code points | you need a plain, exact baseline | facts sit on cuts |
| C02 | words | plain prose with spaces | word lengths vary; Arabic clitics |
| C03 | lab tokens | token-shaped budgets in the lab | you need real model token counts |
| C04 | overlapping windows | boundary facts matter | storage and duplicate hits grow |
| C05 | separator ladder | mixed text, a sound default | separator level ignores meaning |
| C06 | sentences | QA over prose | abbreviations, very long sentences |
| C07 | paragraphs | well-formed paragraphs | tiny or giant paragraphs |
| C21 | sentence, clause, word, script | Arabic and English mixed | other scripts count as "other" |
| C08 | Markdown sections | docs with headings | no headings, setext headings |
| C09 | HTML blocks | web pages with boilerplate | real repeated content gets suppressed |
| C10 | JSON members | config and API data | huge scalars, JSON Lines |
| C12 | table rows + header | pipe and TSV tables | merged cells, HTML tables |
| C13 | declaration regex | many languages, no parser | regex sees code inside strings |
| C14 | Python AST | Python code | other languages |
| C15 | embedding distance | topic shifts | one-topic text still gets breaks |
| C16 | LLM breaks, quote-checked | messy topical text | cost, run-to-run variance |
| C17 | propositions, quote-checked | fact lookup | paraphrases and numbers, cost |
| C19 | rules router | mixed documents | thresholds misclassify |
| C18 | parents + children | precise match plus context | the answer spans two parents |
| C11 | planned | (no code) | needs layout blocks and reading order |

## 2.11 Open items for both phases

- C11 has no implementation.
- C03 uses `lab-regex-v1`, not a model tokenizer.
- No ANN index; exact cosine only.
- Proposition indexing (Dense X style) is not wired.
- The span report is offline and small; nothing is benchmarked.
- Arabic PDF geometry is untested; no OCR; PDFium runs in-process.
- The source bundle is not signed.
- Citation checks prove position and form, not truth.
