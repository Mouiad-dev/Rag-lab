# Phase 9 and Phase 10: the web UI, security, real sign-in and the release path

Course handbook and narration source. Date of writing: 2026-12-08. Branch `p1/toolchain-and-skeleton`.

How to read this chapter:

- Every claim points at a real file with line numbers. Line numbers were checked on 2026-12-08 and can drift after later commits.
- Code excerpts are short (15 lines or fewer). Read the file for the full picture.
- "Done" in this chapter means what `docs/PROGRESS.md` says. "Built and tested offline" is not the same as "run against a real stack". Each step says which one it is.
- Status words follow the repo: planned, implemented, tested, benchmarked. Nothing in Phase 9 or Phase 10 is benchmarked.

---

## Part A. Honest status in one page

| Step | What | Status (from `docs/PROGRESS.md` rows 95-115) |
|------|------|------|
| P9.1 | Web shell, i18n, typed API client | done 2026-12-04 |
| P9.2 | Documents, source inspector, chunking playground | done 2026-12-04 |
| P9.2b | PDF page pictures and regions | done 2026-12-08; Arabic PDF geometry untested, no OCR, PDFium in-process, manual run not done |
| P9.3 | Retrieval playground, pipeline builder, settings | done 2026-12-04; live preview (R19) not run |
| P9.4 | Assistant streaming chat, tasks, approvals, cancel | done 2026-12-05; manual check against a running API and Ollama not run |
| P9.5 | Experiments, catalogue, Scout review | done 2026-12-05; `-m db` tests 176 passed on 2026-12-06 |
| P10.1 | Security pass | done 2026-12-08; CI security jobs green on PR #2 (run 47643987106) and PR #3 |
| P10.1b | Real authentication, requester != approver | done 2026-12-06; manual browser check not run |
| P10.2 | One-command install | done offline; CI `quickstart-smoke` green on PR #3 (fake model); real-model quickstart not run |
| P10.3 | Documentation | done 2026-12-06; link check PASS on 563 files |
| P10.4 | Release engineering | done offline; release workflow never run |
| P10.5 | Public v0.1.0 | docs ready; owner checklist mostly open; nothing tagged or published |
| P10.6 | Follow-up fixes (run actor, schedules, Scout run-now, etc.) | done 2026-12-08 |
| P10.7 | Audit fixes 2026-12-08 (worker sandbox wiring, settings-only config, ML import guard, docs drift) | done 2026-12-08, commit a68f8e8 (reviewed; `tasks.py check` 5017 passed, 211 skipped); Docker sandbox through the worker not run live |

Release truth, said plainly: **v0.1.0 is not tagged. No image is published. PR #3 is pushed and its 10 CI jobs were green, but it is not merged.** The remaining work is the owner checklist in `docs/release/LAUNCH_CHECKLIST.md`.

Last recorded full checks (PROGRESS History 2026-12-08): `uv run python scripts/tasks.py check` -> exit 0, 4998 passed, 211 skipped; `uv run pytest -m db -q` -> 195 passed, 3 skipped; web `npx vitest run` -> 215 passed; `npm run check:api` OK.

---

# Phase 9: the web UI

## 9.0 Goal

Before Phase 9, RAG Foundry was an API, a worker and command-line tools. Phase 9 adds a browser app so a person can do the whole lab loop without the command line:

1. upload a document and look at the extracted text,
2. compare chunking strategies on that text,
3. build a retrieval pipeline and try it on a query,
4. ask the assistant and watch the answer stream in with citations,
5. click a citation and land on the exact source span (and, for PDFs, the region on the page picture),
6. watch jobs and decide approvals,
7. browse experiments, the technique catalogue and Tech Scout proposals.

The UI is bilingual. English is left-to-right (LTR). Arabic is right-to-left (RTL). Both have the same set of strings.

Two rules shape every screen:

- **The browser never holds secrets other than the user's own API token.** Provider keys stay on the server. The settings page shows only whether a key is present.
- **Server data that came from documents, the web or tools is untrusted.** It is rendered as text, never as HTML.

## 9.1 Flow of the phase

1. P9.1 builds the shell: React 19, TypeScript, Vite, i18n with direction flip, a typed client generated from the API's OpenAPI file, and a CI check that the client is current.
2. P9.2 adds the document workspace, the source inspector (anchors highlight exact spans) and the chunking playground (strategies side by side).
3. P9.2b (a follow-up done later) adds PDF page pictures and region boxes for anchors.
4. P9.3 adds the retrieval playground, the pipeline builder with validation before run, and the provider settings view (key status only).
5. P9.4 adds the assistant (SSE streaming with replay), the tasks view, approvals and cancel.
6. P9.5 adds the experiments dashboard, the catalogue browser and the Scout review screen.

```mermaid
flowchart LR
  subgraph Browser["apps/web (React 19 + Vite)"]
    Shell["Shell: header, nav, language, sign-in"]
    Docs["Documents + Version page"]
    Insp["Source inspector"]
    Pdf["PDF page panel"]
    Chunk["Chunking playground"]
    Pipe["Pipeline builder"]
    Ret["Retrieval playground"]
    Set["Settings (key status)"]
    Asst["Assistant (SSE)"]
    Tasks["Tasks + approvals"]
    Exp["Experiments"]
    Cat["Catalogue"]
    Scout["Scout review"]
  end
  Client["openapi-fetch client\n(types from openapi.json)"]
  SSE["fetch-based SSE client\n(Last-Event-ID)"]
  API["FastAPI apps/api"]
  Hub["RunHub (in-process)"]
  PG[("Postgres:\nrun_events, approval_requests,\npdf_page_sets, ...")]
  Worker["Worker: pdf_pages.build, jobs"]
  Shell --> Client
  Docs & Insp & Chunk & Pipe & Ret & Set & Tasks & Exp & Cat & Scout --> Client
  Pdf --> Client
  Asst --> SSE
  Client --> API
  SSE --> API
  API --> Hub --> PG
  API --> PG
  Worker --> PG
```

---

## 9.2 Step P9.1: the web shell

### What was built

- A Vite app in `apps/web` with React 19.3.1, TypeScript 6.0.3, Vite 8.3.8, TanStack Query 5.108.1, TanStack Router 1.170.46, i18next 27.2.2 and openapi-fetch 0.17.0. All versions are exact pins in `apps/web/package.json` (no `^` ranges).
- An i18n module that flips page direction when the language changes.
- A typed API client whose types are generated from `apps/api/openapi.json`.
- A CI job that fails when the generated types are stale.

### How the language switch flips direction

The whole flip is one event handler. It is registered before i18next starts, so the first language also sets the page direction.

`apps/web/src/i18n/index.ts:23-41`:

```ts
// Registered before init() so the initial language also sets <html lang/dir>.
i18n.on("languageChanged", (lng) => {
  document.documentElement.lang = lng;
  document.documentElement.dir = i18n.dir(lng);
  try {
    window.localStorage.setItem(STORAGE_KEY, lng);
  } catch {
    // Storage may be unavailable (private mode); the switch still works.
  }
});
```

Step by step:

1. On startup, `readStoredLanguage()` (lines 14-21) reads `localStorage["ragf.lang"]`. Only `en` or `ar` is accepted. Anything else falls back to `en`.
2. `init()` (lines 34-41) loads both JSON catalogues (`locales/en.json`, `locales/ar.json`, 576 lines each). `keySeparator: false` means keys like `"pipelines.issue.wrong_stage"` are flat strings, not nested objects.
3. When the language changes, i18next fires `languageChanged`. The handler sets `<html lang>` and `<html dir>`. `i18n.dir("ar")` returns `rtl`; `i18n.dir("en")` returns `ltr`.
4. The browser then mirrors the layout. The CSS uses logical properties such as `margin-inline-start` (`apps/web/src/components/Shell.css:59`), so spacing follows the reading direction without separate RTL rules.
5. The language choice is stored in `localStorage`. This is a preference, not a secret.

The button is in `apps/web/src/components/LanguageSwitch.tsx:4-17`. It shows the name of the *other* language ("العربية" when English is active). Its accessible name contains the visible text, for WCAG 2.5.3.

Many user-text elements also use `dir="auto"` (for example each block in the source inspector), so a mixed Arabic and English paragraph shows in its own natural direction even inside an English page.

### How the client is generated and checked

The chain is: Python API -> `openapi.json` -> TypeScript types -> typed client.

1. `uv run python scripts/export_openapi.py` writes `apps/api/openapi.json` from the FastAPI app. `--check` fails if the file is stale (run by `scripts/tasks.py check`).
2. `npm run gen:api` runs `openapi-typescript ../api/openapi.json -o src/api/schema.d.ts` (`apps/web/package.json`, scripts block). `schema.d.ts` is 4,248 lines and is committed.
3. `apps/web/src/api/client.ts:30-34` creates the client with `createClient<paths>()`. Every call is typed by path. A wrong path or wrong body field is a TypeScript error. The test `client.test.ts:21` ("rejects unknown paths at type level") proves this.
4. `npm run check:api` runs `apps/web/scripts/check-api.mjs`. It regenerates the types into a temp folder and compares them byte for byte, after normalising line endings.

`apps/web/scripts/check-api.mjs:16-31` (core part):

```js
const tmp = mkdtempSync(join(tmpdir(), "ragf-api-"));
try {
  const out = join(tmp, "schema.d.ts");
  execFileSync(process.execPath, [cli, spec, "-o", out], { stdio: "pipe" });
  let current;
  try {
    current = readFileSync(committed);
  } catch {
    console.error(stale);
    process.exit(1);
  }
  if (norm(current) !== norm(readFileSync(out))) {
    console.error(stale);
    process.exit(1);
  }
```

In CI, the `web` job (`.github/workflows/ci.yml:181-202`) runs `npm ci`, `npm run check:api`, `lint`, `format:check`, `typecheck`, `npm test` and `npm run build`. So an API change without regenerated types fails CI. This is the "client generated in CI" acceptance of the roadmap: CI regenerates and compares, it does not commit.

### The client and the bearer token

The same client later (P10.1b) gets an auth middleware. `apps/web/src/api/client.ts:15-28`:

```ts
const authMiddleware: Middleware = {
  onRequest({ request }) {
    const token = getToken();
    if (token === null) return undefined;
    request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
  async onResponse({ request, response }) {
    if (response.status === 401 || response.status === 429) {
      await reportAuthResponse(response, bearerToken(request.headers.get("Authorization")));
    }
    return undefined;
  },
};
```

The token is added only when one exists. 401 and 429 answers are turned into auth events (see Phase 10, P10.1b).

### Router and data fetching

- `apps/web/src/main.tsx:12` creates one `QueryClient` with `retry: 1`. TanStack Query caches every server read under a key such as `["pipelines", PROJECT_ID]`.
- `apps/web/src/router.tsx` builds the route tree with `createRoute`. Routes: `/`, `/documents`, `/documents/$documentId/versions/$versionId`, `/chunking`, `/settings`, `/pipelines`, `/retrieval`, `/tasks`, `/assistant`, `/experiments`, `/catalogue`, `/scout`.
- Search parameters are validated, never trusted. `validateVersionSearch` (`router.tsx:47-63`) accepts only safe IDs (`/^[A-Za-z0-9_.:-]{1,128}$/`) and non-negative integers; `start` and `end` are kept only if `start <= end`. Invalid values are dropped, not thrown.
- The project ID comes from `apps/web/src/config.ts` (`VITE_PROJECT_ID`, default is the local dev project). The server still decides scope from the token; the client value is only the route parameter.

### UI screen: the shell (what a user sees)

- A header with the title "RAG Foundry" on the start side.
- On the end side: an API status indicator (`ApiStatus.tsx`, it calls `/health`), a "Sign in" or "Sign out" button, and the language button.
- A navigation list labelled "Sections": Documents, Chunking, Retrieval, Pipelines, Settings, Assistant, Tasks, Experiments, Catalogue, Scout (`PlannedNav.tsx`). Sections not built yet show "planned (phase)".
- A main area. With no section open it says "No sections are available yet. They are planned for later steps."
- In dev mode a status banner appears at the top of the main area. If the token's projects do not include this project, the main area shows a project-mismatch alert instead of the page.
- In Arabic the whole layout mirrors: header actions move to the left, text aligns right.

### Tests

`apps/web/src/i18n/i18n.test.tsx`: starts in English LTR (line 29); switching to Arabic sets `rtl` and the Arabic title (36); switching back restores `ltr` (45); **English and Arabic catalogues have identical keys** (54); stored language is read on startup (58); an unsupported stored value is ignored (66). `Shell.test.tsx` and `client.test.ts` cover the header and the client.

### Limits

- Arabic strings have not had a native-speaker review (LAUNCH_CHECKLIST item, open).
- The project ID is a build-time setting, not a project picker.

---

## 9.3 Step P9.2: documents and chunking

### What was built

- **Document workspace** (`apps/web/src/documents/DocumentsPage.tsx`): upload, list with paging.
- **Version page** (`VersionPage.tsx`): versions, extraction views, the "Extract" action, and the source inspector.
- **Source inspector** (`SourceInspector.tsx`): shows a view's canonical text block by block and highlights the exact span of an anchor.
- **Chunking playground** (`apps/web/src/chunking/ChunkingPage.tsx`, `SpanColumns.tsx`): runs up to four chunking strategies on the same view and shows them side by side.
- API routes it uses: `anchors:resolve` (`apps/api/src/rag_foundry_api/anchors.py`) and `chunking:preview` (`apps/api/src/rag_foundry_api/chunking.py:180-243`).

### How anchors highlight exact spans

The key problem: the API counts text offsets in **Unicode code points**. JavaScript strings are indexed in **UTF-16 code units**. An emoji or some rare characters take two units, so using API offsets directly on a JS string would shift every later highlight.

The fix is in `apps/web/src/text/codepoints.ts:5-30`. It builds a table from code-point index to UTF-16 index:

```ts
export function makeCpIndex(text: string): Uint32Array {
  const units: number[] = [];
  let unit = 0;
  for (const ch of text) {
    units.push(unit);
    unit += ch.length;
  }
  units.push(unit);
  return Uint32Array.from(units);
}
```

`for (const ch of text)` iterates by code point. `ch.length` is 1 or 2 units. `cpSlice` then slices with the table and clamps out-of-range values.

The inspector takes a simpler route for its own render: it splits the canonical text into an array of code points once (`SourceInspector.tsx:242-243`, `Array.from(data.canonical_text)`). Block offsets index this array directly.

The highlight flow:

1. The user pastes a `SourceAnchor` JSON (or arrives by a citation link, see P9.4). `parseAnchorRequest` (`SourceInspector.tsx:91-115`) checks the shape and accepts one anchor or a list.
2. The page posts to `/api/v1/projects/{project_id}/anchors:resolve` (`SourceInspector.tsx:166-177`). A 422 means the anchor is invalid.
3. Only a result with `status === "exact"` **for an anchor that targets this same view** is highlighted (`SourceInspector.tsx:207-217`). Other statuses show a reason: not found, prefix mismatch, page mismatch, range out of bounds, unsupported precision.
4. The render splits the block into three parts: before, the `<mark>`, after. `SourceInspector.tsx:289-307`:

```tsx
const chars = points.slice(b.start, b.end);
const h = effective?.blockId === b.block_id ? effective : null;
...
{h ? (
  <>
    {chars.slice(0, h.start).join("")}
    <mark ref={markRef}>{chars.slice(h.start, h.end).join("")}</mark>
    {chars.slice(h.end).join("")}
  </>
) : (
  chars.join("")
)}
```

5. The page scrolls the `<mark>` into view (`scrollIntoView({ block: "center" })`, line 272). If a deep link only names a block (no range), that block gets an outline instead.

Because the text is rendered as React text nodes, any HTML inside a document is shown as text. Nothing is injected as HTML.

### Deep links from citations

`apps/web/src/documents/sourceLink.ts:15-32` turns an anchor into a route: `/documents/$documentId/versions/$versionId?view=...&block=...&start=...&end=...`. The version route re-validates the search (`router.tsx:89-113`) and passes `initialTarget` to the inspector. This is how "citation click opens source" works.

### How chunking strategies are compared side by side

1. The strategy list is fixed in `apps/web/src/chunking/strategies.ts:10-38`: exactly the catalogue entries with category `chunking` and status `implemented` (C01-C10, C12-C19, C21). C11 is still planned, so it is not offered. A test compares this list with `config/techniques.json`.
2. The user picks a document, a version and a view, then adds up to four strategy rows. Each row has a label, a technique, and a JSON config box (prefilled with defaults such as `{"chunk_size": 800}` for C01).
3. The page posts all rows in one call to `chunking:preview`.
4. The API (`chunking.py:180-236`) checks scope, refuses views over 2,000,000 characters (413 `view_too_large`), loads the stored view, and runs each plugin **in a thread** (`asyncio.to_thread`) so the event loop is not blocked. The request model allows 1 to 4 strategies (`chunking.py:37`). Results over 5,000 chunks are reported as `too_many_chunks` (line 22). A strategy that needs a model provider returns `requires_models` instead of failing the request. A structured strategy that cannot parse the input (for example C10 JSON on plain text) returns `not_applicable`.
5. `SpanColumns.tsx` draws one column per strategy. Each chunk starts with a numbered marker; chunks alternate solid and dashed underlines, so overlaps are visible without colour. Each chunk shows its code-point range and heading path.

Nothing here calls a paid model, and the page says so ("Token counts are estimates and nothing here runs a model" style intro).

### What is stored

Nothing new for the playground. It reads stored extraction views and returns a preview. Chunks are not saved.

### UI screens

- **Documents**: a heading, a file picker with "Upload", a list of documents with "latest version N", and Previous/Next page buttons. Empty state: "No documents yet. Upload one to begin."
- **Version page**: "Back to documents", a list of versions ("Version N"), each with extraction views and an "Extract" button. Below: the source inspector with a text box for an anchor, a "Resolve anchor" button, a status line ("Exact match", or a reason), and the document blocks with the highlighted span.
- **Chunking**: an intro, a "View" fieldset with three selects (Document, Version, View, each showing extractor, version and character count), strategy rows with "Add strategy", a "Compare" button, and then the columns.

### Tests

`documents.test.tsx`, `inspector.test.tsx` (539 lines), `sourceLink.test.ts`, `chunking.test.tsx`, `codepoints.test.ts` in `apps/web/src`; API tests `tests/api/test_anchors.py`, `tests/api/test_anchors_db.py`, `tests/api/test_chunking_preview.py`.

### Limits

PDF regions were deferred from P9.2 to P9.2b (next section). P9.2 itself highlights text only.

---

## 9.4 Step P9.2b: PDF page pictures and anchor regions

This step was deferred from P9.2 and built on 2026-12-08 (P9.2b-01..05). Design: `docs/decisions/ADR-0031-pdf-page-regions.md`.

### What was built

- Character geometry from PDFium through the locked `pypdfium2==5.14.0` (ADR-0031 D1). No new dependency.
- A worker job `pdf_pages.build` that renders page PNGs and writes geometry JSON (D2). The API never loads PDFium.
- A new table `pdf_page_sets` (migration `0023_pdf_page_sets`, after `0022_job_schedule_unique`).
- API routes in `apps/api/src/rag_foundry_api/page_sets.py:243-262`:
  - `POST /api/v1/projects/{project_id}/views/{view_id}/pages` -> 202, enqueue the build job (422 `unsupported_media` for non-PDF views),
  - `GET .../views/{view_id}/pages` -> page list,
  - `GET .../views/{view_id}/pages/{page_index}/image` -> PNG,
  - `POST .../anchors:regions` -> regions for anchors (new additive contract v1.0; `SourceAnchor` v1 is unchanged, D7).
- A web panel `apps/web/src/documents/PdfPagePanel.tsx`.

### How regions are computed

The pure function is `regions_for` in `packages/ingestion/src/rag_foundry_ingestion/page_regions.py:125-170`. This file does not import pypdfium2, so the API can run it.

1. Take the selected code points `[start, end)` of the block. Skip spaces.
2. Look up each selected character's box. If none has a box -> `page_only` with reason `no_char_boxes`.
3. Group boxes into lines: consecutive boxes whose vertical extents overlap enough are merged into one union rectangle.
4. Coordinates are integers in `[0, 100000]` in the upright page, top-left origin (D5). They are divided by `UNIT` into fractions for the response.
5. Decide precision (D6):
   - `inexact_mapping` if the canonical-to-raw text mapping is not exact,
   - `partial_boxes` if some selected characters have no box,
   - `overlaps_unselected` if the centre of any **unselected** character falls inside a region,
   - otherwise `exact_region`. Any reason makes it `approximate_region`.

The centre test stays in integers by doubling (line comment "twice the centre, to stay in integers"):

```python
cx2, cy2 = b[0] + b[2], b[1] + b[3]  # twice the centre, to stay in integers
if any(r[0] * 2 <= cx2 <= r[2] * 2 and r[1] * 2 <= cy2 <= r[3] * 2 for r in lines):
    reason = "overlaps_unselected"
    break
```

No coordinate and no confidence number is ever invented. A region is either measured or marked as approximate with a reason.

### How the page picture is shown safely

- The image comes only from this API, with the bearer header, fetched as a blob (`PdfPagePanel.tsx:139`, `parseAs: "blob"`), turned into a `blob:` URL, and revoked on cleanup (line 155). No CDN, no pdf.js download (D8).
- Region boxes are absolutely positioned `<span>`s in percent of the picture (`PdfPagePanel.tsx:29` and `219-235`), so they scale with the image. Each box has an outline and a light yellow fill and ignores pointer events.
- The build starts only when the user clicks "Prepare page pictures". The panel then polls the job.

### Limits (D9 and Known gaps)

- 300 pages per page set, render scale 1.5, 4,000,000 pixels per page.
- Arabic and RTL PDF geometry is untested (the Standard-14 fonts cannot show Arabic; a font-embedded fixture needs an owner-approved font).
- No OCR. Scanned pages are `page_only`.
- PDFium runs inside the worker process. A native crash can take the worker down.
- No purge of stored PNG and geometry objects. A view with a page set cannot be deleted until the row is removed.
- The P9.2b manual run with API and worker was not done.

### UI screen: PDF page panel

Inside the inspector, after an exact anchor on a PDF view: a section "PDF page view". If pictures are not ready: "Page pictures not prepared" and a "Prepare page pictures" button, then "Preparing page pictures...". When ready: the page image with yellow boxes over the span, and a precision label ("Exact region", "Approximate region" plus a reason such as "The region also covers text outside the span", or "Page only: page N, no region"). A failure shows "Preparing page pictures failed (code)".

### Tests

`apps/web/src/documents/PdfPagePanel.test.tsx` (224 lines), `tests/api/test_page_sets.py`, plus ingestion tests for `page_regions.py`. The migration was checked with upgrade head, downgrade to `0021_auth` and `0022_job_schedule_unique`, and upgrade head again (PROGRESS History 2026-12-08).

---

## 9.5 Step P9.3: retrieval playground, pipeline builder and settings

### What was built

- **Pipeline builder** (`apps/web/src/pipelines/PipelinesPage.tsx`, `PipelineBuilder.tsx`): pick an index version, a retriever, up to two selectors and an optional reranker; validate; save with revisions. Saved pipelines are stored by `apps/api/src/rag_foundry_api/saved_pipelines.py` (ADR-0028).
- **Retrieval playground** (`apps/web/src/retrieval/RetrievalPage.tsx`, `HitList.tsx`): choose a saved or custom pipeline, type a query, run. Shows hits, score components, stages and pins.
- **Settings view** (`apps/web/src/settings/SettingsPage.tsx`, API `settings_view.py`): models, endpoints, profiles, stage bindings, and key status.

### How an incompatible pipeline is caught before the run

The acceptance rule is "an incompatible pipeline shows a validation error before run". It is enforced in two places.

1. **Server**: `POST /api/v1/projects/{project_id}/pipelines:validate` (`apps/api/src/rag_foundry_api/pipelines.py:85-119`). It loads the index version in scope and calls `validate_pipeline` from `rag_foundry_indexing.playground`. It calls no model. It returns `valid` and a list of issues with `code`, `stage`, `technique_id` and `fields`. Issue codes include `wrong_stage`, `not_in_playground`, `duplicate_selector`, `incompatible_embedding` (the index was built with a different embedding model), `index_not_ready`, `fts_unavailable`, `lexical_corpus_too_large`, `reranker_unavailable`, `rerank_too_many_candidates`, `technique_unavailable`, `unknown_technique`.
2. **Client**: the retrieval page always validates first and stops if there are issues. `apps/web/src/retrieval/RetrievalPage.tsx:113-130`:

```ts
const validated = await client.POST("/api/v1/projects/{project_id}/pipelines:validate", {
  ...
});
if (validated.error || !validated.data) {
  throw new ApiFailure(errorCode(validated.error, validated.response.status));
}
if (!validated.data.valid || validated.data.issues.length > 0) {
  return { kind: "issues", issues: validated.data.issues };
}
const result = await client.POST("/api/v1/projects/{project_id}/retrieval:preview", {
```

So `retrieval:preview` is never called for an invalid pipeline. Each issue is shown as "stage: message" in the user's language.

The builder also blocks sending when a stage config box is not valid JSON (`PipelinesPage.tsx:143-145`, `canSend`).

### How the settings page shows key status, never values

- `packages/providers/src/rag_foundry_providers/key_status.py:11-20` returns only `present`, `missing` or `not_required`. It reads the key, then deletes the local variable; the value never leaves the function.
- `settings_view.py:18-32` `origin()` reduces any URL to `scheme://host[:port]`. Path, user info and query are dropped, so a URL with an embedded secret is not shown.
- The page notes: "Keys are set in the server environment, never in the browser. This page only shows whether a key is present." and "Key status as seen by the API process; the worker may differ."

### What is stored

Saved pipelines (name, revision, spec JSON, who updated). The retrieval preview stores nothing.

### UI screens

- **Pipelines**: an intro, a table of saved pipelines (name, revision, updated by), an "Open by ID" box, and the builder: Name, an "Index version" select (empty state shows the command to build one), a retriever, "Selector 1/2" rows with add/remove, a reranker select ("No reranker"), config JSON boxes, and buttons Validate, Save, Delete. Messages: "Pipeline is valid.", or a list of issues; save errors such as "A pipeline with this name already exists."
- **Retrieval**: pick "Custom pipeline (not saved)" or a saved one, a query box with a "count / max characters" counter, a Run button. Results: ranked hits ("Rank N", "View id", "Score components", anchors as "Text range a to b", a note "Chunk IDs are index-scoped, not stable"), a stage table (technique, fidelity, hits out), pins (index version, embedding key prefix, reranker model) and usage (rerank calls). Errors such as "The model provider is not reachable. Start Ollama and try again."
- **Settings**: tables for models (ID, kind, provider, model, local, declared capabilities, origin), endpoints (adapter, key variable name, key status shown as "present", "missing" or "not needed"), profiles and stage bindings, plus the providers file status.

### Tests

`pipelines.test.tsx`, `retrieval.test.tsx`, `settings.test.tsx`; API `tests/api/test_pipelines.py`, `test_saved_pipelines.py`, `test_settings_view.py`.

### Limits

The R19 live preview was not run (PROGRESS row P9.3).

---

## 9.6 Step P9.4: assistant streaming, tasks, approvals and cancel

Design: `docs/decisions/ADR-0029-assistant-streaming-tasks-approvals.md` (D1-D9).

### What was built

- Server: `RunHub` (`apps/api/src/rag_foundry_api/run_hub.py`) and three routes (`run_stream.py:169-184`):
  - `POST /api/v1/projects/{project_id}/runs:stream` -> 202 with `run_id`,
  - `GET .../runs/{run_id}/events` -> server-sent events,
  - `POST .../runs/{run_id}/cancel`.
- Migration `0019_run_events_and_approvals`: tables `run_events` and `approval_requests`.
- Web: a fetch-based SSE client (`apps/web/src/api/sse.ts`), the assistant page (`assistant/AssistantPage.tsx`, `AnswerView.tsx`, `runState.ts`), and the tasks page (`tasks/TasksPage.tsx`).

### Event model

Each run event has `run_id`, `seq` (1, 2, 3, ...), `at`, `type` and `data`. Types: `run_started`, `stage`, `evidence`, `answer_delta`, `approval_required`, and the terminal types `run_completed`, `run_failed`, `run_cancelled`.

On the wire, each SSE frame has `id` = seq, `event` = type, `data` = the event JSON (`run_stream.py:157-159`). A ping comment is sent every 15 seconds of silence.

### What is stored

`packages/storage/src/rag_foundry_storage/sql/migrations/versions/0019_run_events_and_approvals.py:14-21`:

- `run_events(tenant_id, project_id, run_id, seq, type, at, data_json)`, primary key `(tenant_id, project_id, run_id, seq)`, a size check of 262,144 bytes on `data_json`.
- **Every event except `answer_delta` is stored.** Deltas use up a `seq` number but are kept only in memory. So a later replay from the database has seq gaps and no draft text. The question text is never stored.
- `data_json` is `text`, not `jsonb`, so stored bytes stay stable.

In the browser, the assistant stores `{run_id, lastSeq}` in `sessionStorage` under `rf.assistant.<projectId>` (`AssistantPage.tsx:31-33`). It is cleared on a terminal event or a failed connection. One project's run is never resumed in another project.

### How the RunHub works (server side)

**Start** (`run_hub.py:137-161`):

1. Refuse if there is no actor (`actor_required`).
2. Run `precheck` (request errors become 4xx before the 202).
3. Reserve a concurrency slot (shared with the sync runner).
4. Register the run as **live before** `run_started` is persisted (line 147). This ordering is the trick that makes "every event exactly once" possible.
5. Emit `run_started`, then start the run as an asyncio task. When the task ends, the slot is released.

**Emit** (`run_hub.py:213-231`), all under the run's lock:

```python
async with live.lock:
    if live.terminal is not None or (live.cancelling and type_ != "run_cancelled"):
        return
    live.seq += 1
    event = self._build(live, live.seq, type_, data)
    if len(event.model_dump_json().encode("utf-8")) > MAX_EVENT_BYTES:
        event = self._build(live, live.seq, "run_failed", {"code": "event_too_large", "retryable": False})
    if event.type is RunEventType.ANSWER_DELTA:
        live.deltas[event.seq] = event
        while len(live.deltas) > self._delta_buffer:
            live.deltas.popitem(last=False)
    else:
        await self._persist(live.scope, event)
    if event.type.value in _TERMINAL:
        live.terminal = event
        self._schedule_drop(live)
    self._deliver(live, event)
```

- Deltas go into a bounded in-memory buffer (default 2,000).
- Other events are written to Postgres.
- A terminal event schedules the live state to be dropped after a **grace window** (default 60 seconds, `grace_s`, line 126; `_schedule_drop` lines 263-270).
- `_deliver` (lines 253-261) puts the event on each subscriber's queue (max 256). If a queue is full, that subscriber is closed. Its stream ends **without** a terminal event, and the client resumes by seq.

### The replay algorithm (subscribe)

`run_hub.py:274-293`. Given `after_seq` from `Last-Event-ID`:

1. **Run not live** (finished more than 60 s ago, or the API restarted): call `_settle_interrupted` (lines 328-355). If the last stored event is not terminal, the run never finished, so write one `run_failed{run_interrupted}` with `seq = last + 1`. If two readers race, the second gets a `seq_conflict` and re-reads. Then `_replay` (lines 357-368) pages through Postgres 500 events at a time. This is the **Postgres fallback**.
2. **Run live**: under the run's lock, merge three sources into one map keyed by seq:
   - stored events after `after_seq` (from Postgres),
   - buffered deltas after `after_seq` (from memory),
   - the terminal event if it exists and is after `after_seq`.
   Then, still under the lock, register the subscriber (unless the run is already finished).
3. Yield the merged backlog in seq order, then live events from the queue, until a terminal event.

Because the backlog is read and the subscriber is registered under the same lock that `_emit` uses, no event can fall between "read the backlog" and "start listening". That is why the tests can assert "no duplicate or missing event".

`run_stream.py:115-118` validates the incoming id: only 1-19 digits, at most 2^63-1; otherwise 422 `invalid_last_event_id`. `Last-Event-ID` wins over `?after=` (line 139).

Single process rule (ADR-0029 D1): the hub lives in one API process. With `WEB_CONCURRENCY > 1` all three routes answer 503 `streamed_runs_single_process` (`run_stream.py:61-63`).

A pure ASGI guard, `SseDisconnectGuard` (`run_stream.py:75-112`), swallows only the "client already gone" error group after the response started, so a closed browser tab does not log a traceback.

### Cancel

`run_hub.py:372-399`. Cancel is idempotent:

- First cancel: set `cancelling`, cancel the task, wait for it, release the slot, emit `run_cancelled`.
- A concurrent second cancel waits for the first to finish and returns the same result.
- Cancel after completion returns the existing terminal type (`run_completed` or `run_failed`).
- A client disconnect does **not** cancel the run.

### How the browser client resumes (client side)

`apps/web/src/api/sse.ts` does not use `EventSource`, because `EventSource` cannot send an `Authorization` header. It uses `fetch` and its own WHATWG-style parser.

**Parser** (`sse.ts:23-125`): handles CR, LF and CRLF (even a CRLF split across two chunks, via `skipLf`), joins multiple `data` lines with `\n`, ignores comments (`:` lines), strips one BOM, ignores an `id` containing NUL, and drops a trailing incomplete event at the end.

**Subscribe loop** (`sse.ts:161-251`):

1. Send `Accept: text/event-stream`, `Last-Event-ID` (if known) and `Authorization` (if a token exists). The token never goes into the URL.
2. Any 4xx answer stops for good: a 401 or 429 raises an auth event; a 404 is a single fetch then "failed" (lines 179-185).
3. Each frame with a numeric id is checked against the last seen seq. **Duplicates are dropped** (lines 195-200):

```ts
if (frame.id !== undefined && NUMERIC.test(frame.id)) {
  const seq = Number(frame.id);
  if (seq <= lastSeq) return;
  lastSeq = seq;
  lastId = frame.id;
}
```

4. Stop on a terminal event.
5. A clean end **without** a terminal event (the server closed a slow subscriber) is a reconnect, not a failure. If any frame arrived, the failure counter resets.
6. Back-off: 1, 2, 4, 8, 15 seconds, then 15 s again; give up after 8 tries (`BACKOFF_MS`, `MAX_TRIES`, lines 139-140, loop at 238-248).
7. If the page's event handler throws, the subscription ends as "failed" and event data is never logged.

**Assistant page** (`AssistantPage.tsx:95-128`): on each non-terminal event it writes `{run_id, lastSeq}` to `sessionStorage`. After a page reload, it reads that record and resubscribes with `lastEventId`. The state reducer (`runState.ts:98-146`) builds the view:

- `answer_delta` appends to `draft`, shown with the label "Draft, checking citations. This text is not verified yet."
- `run_completed` replaces the draft with the checked answer (it is authoritative, ADR-0029 D5).
- `run_failed` and `run_cancelled` clear the draft.
- An abstention removes the draft and shows a reason ("No matching evidence was found.", "The answer had no citations.", and so on).

### Citations open the source

`apps/web/src/assistant/AnswerView.tsx:15-43` splits the answer text into text nodes and links. Only markers listed in `response.citations` become links; an uncited `[S9]` stays plain text. Each link uses `sourceLink(anchor)` to open the version page with the exact span highlighted (section 9.3). A citation with no anchors stays plain text.

### Tasks, jobs and approvals

**Approval binding** (ADR-0029 D6). An approval request binds:

- `source_id` and `tool`,
- `args_sha256` = SHA-256 of the **canonical** arguments,
- `call_actor` (who asked),
- scope (tenant and project),
- `expires_at` (default 15 minutes),
- optional origin `run_id`.

Canonical arguments: `packages/tools/src/rag_foundry_tools/tooling/canonical.py:25-37`. Only flat objects of string, bool, int or null are allowed. They are encoded as JSON with sorted keys, no spaces, ASCII only, then hashed. The same arguments always give the same hash; any change gives a new hash.

**Gate** (`packages/tools/src/rag_foundry_tools/tooling/approval_gate.py:94-126`): a write tool call with no actor fails `actor_required`. It snapshots the args, validates them against the tool schema, checks the schema hash did not change, hashes the args, and looks up the latest request for the same binding:

- none -> create a request, fail `approval_pending` (with the new id),
- rejected -> `approval_denied`,
- expired -> create a new one, `approval_expired`,
- pending -> `approval_pending`,
- approved and not expired -> the call may run.

"Resume" means re-running after the decision. There is no in-place resume (ADR-0029 D8).

**Decide** (`apps/api/src/rag_foundry_api/approvals.py:119-144` and `packages/storage/src/rag_foundry_storage/sql/approval_repository.py:187-223`). The client sends `decision` and the `args_sha256` it was shown. The repository locks the row and checks, in order: still pending (`approval_not_pending`); requester is not the approver unless the project allows it (`approval_self_decision`, added in P10.1b); not expired (`approval_expired`, and nothing is written); **the hash the reviewer saw equals the stored hash** (`approval_args_changed`). So a reviewer can never approve arguments they did not see.

**What is stored**: `approval_requests` (migration 0019, lines 22-34) with checks: args at most 16 KiB, a 64-hex hash, `expires_at > requested_at`, status in `pending/approved/rejected`, and `decided_by`/`decided_at` set exactly when status is not pending. "Expired" is computed on read and never written.

### UI screens

- **Assistant**: an intro ("The answer streams as a draft, is checked against the sources, then replaced by the checked answer"), an index version select (or "No retrieval (model only)"), a question box with a code-point counter, "Ask" and "Cancel". During the run: a connection line ("Connecting...", "Connection lost. Reconnecting...", "Connection failed"), stage lines ("Retrieving evidence", "Checking citations"), the evidence list ("Rank N", "used"), the draft with its warning, then the final answer with clickable `[S1]` links and a "Citations" list. If a tool needs approval: "Waiting for approval." with a link to Tasks. In Arabic the question and answer flip to RTL.
- **Tasks**: a "Jobs" table (type, status, attempt, created, actions) with "Cancel" and a confirm dialog ("Cancel this job?" / "Keep job"), polled every 2 seconds while any listed job is active (`TasksPage.tsx:159-162`). An "Approvals" section with tabs (Pending, Approved, Rejected, Expired), the pending tab polled every 5 seconds. Each row shows source, tool, origin run, expiry, a 12-character hash prefix, the arguments as text ("Arguments (untrusted, shown as text)"), Approve and Reject buttons, and a "[self-decided]" badge when the requester decided their own request. A note explains the requester rule. An admin sees a policy toggle.

### Tests

- `tests/api/test_run_hub.py` (24 tests), for example `test_subscribe_right_after_start_sees_run_started_once_and_all_later_events`, `test_race_with_append_that_yields_before_committing`, `test_slow_subscriber_is_closed_without_terminal_and_resumes_by_seq`, `test_interrupted_run_gets_one_run_interrupted_with_two_readers`, `test_cancel_during_inflight_append_yields_one_terminal_and_contiguous_seqs`.
- `tests/api/test_run_stream.py`, for example `test_replay_within_grace_returns_exactly_later_events_including_deltas`, `test_replay_after_grace_serves_persisted_events_only`, `test_mid_run_reconnect_has_no_duplicate_or_missing_event`, `test_multi_process_refuses_all_three_routes`, `test_bad_last_event_id_is_422`, `test_ping_comment_keeps_an_idle_stream_alive`.
- `apps/web/src/api/sse.test.ts`: frames split at every byte boundary including inside an Arabic code point; CR/LF/CRLF; resume with `Last-Event-ID` and drop replays; clean close is a reconnect; back-off 1, 2, 4, 8, 15 s and fail after 8 tries; no reconnect on 401/429.
- `apps/web/src/assistant/assistant.test.tsx`: "a dropped stream reconnects with Last-Event-ID and the answer appears once", "clicking [S1] opens the source with view, block, start and end", "a reload resumes the stored run", "the stored run of one project is not resumed in another".
- `tests/contracts/test_run_events.py`, `tests/api/test_approvals.py`, `apps/web/src/tasks/tasks.test.tsx`.

### Limits and open items

- Single API process only (D1).
- No retention or purge for `run_events` and `approval_requests`.
- No streamed technique in P9.4 calls tools, so nothing emits `approval_required` yet (ADR-0029 D9). R35/R36 have no API route.
- A manual check against a running API and Ollama was not run.

---

## 9.7 Step P9.5: experiments, catalogue and Scout

### What was built

- **Experiments dashboard** (`apps/web/src/experiments/ExperimentsPage.tsx`, API `experiments.py:125-128`): list and detail of stored, frozen experiment runs.
- **Catalogue browser** (`apps/web/src/catalogue/CataloguePage.tsx`, API `catalogue.py:49-71`): the 72 technique entries with filters.
- **Scout review** (`apps/web/src/scout/ScoutPage.tsx`, API `scout.py`): runs, proposals, accept/reject/defer, and a catalogue patch to copy.

### How "approving a proposal changes its status and records the reviewer" works

`apps/api/src/rag_foundry_api/scout.py:141-183`:

1. The body is strict: `decision` is `accept`, `reject` or `defer`; a reject needs a non-empty reason (lines 25-35).
2. The current status is read, then `store.decide(...)` is called with `auth.actor_id` as the reviewer and `expected_status=current.status`. This is an optimistic check: if someone else decided in between, the result is `LOST_RACE` -> 409 `proposal_decision_conflict`.
3. If the proposal was already decided: an identical retry by the same reviewer returns the proposal with no new write; anything else is 409 `proposal_already_decided`.
4. `GET .../decision` returns the audit (decision, actor, time).

Accepting **never edits files**. The screen offers a catalogue patch (`GET .../catalogue-patch`) to apply through a reviewed pull request. Scout output stays `proposed` until a human acts.

P10.6 added `POST .../scout/runs:run-now` (202), admin only (`scout.py:263-264`).

### UI screens

- **Experiments**: a table of runs (recorded at, run id, dataset, techniques, splits, code version, recorded by, actions View/Copy) with "Load more". A run with uncommitted code says "Not reproducible: uncommitted code." Detail: frozen config (dataset sha256, index fingerprint, k values, coverage threshold, held-out splits allowed, techniques with plugin version), summaries per split and group, cases (status, error code, first relevant rank, returned hits), leakage report, and usage. Empty state shows the command to record a run.
- **Catalogue**: "Total entries", counts by implementation status and catalogue status, the line "Implemented is not validated; none is benchmarked unless an entry says so", filters (search id or name, status, phase, "Clear filters"), a table (ID, name, category, phase, status, catalogue status) and a detail panel (mechanism, requirements, date added, implementation path, design reference).
- **Scout**: tabs Proposed, Accepted, Rejected, Deferred; proposal cards (name, family, mechanism, proposal ID); Accept with a dialog ("Accepting does not edit any file") and Reject with a reason box and counter; the catalogue patch with Copy; a runs list with stop reason, counts and usage (input/output tokens and USD). One string (`scout.reviewerNote`) still says the reviewer is the local dev user "until authentication (P10.1)"; since P10.1b the reviewer is the signed-in actor, so this text is stale.

### Tests

`experiments.test.tsx`, `catalogue.test.tsx`, `scout.test.tsx`; API `tests/api/test_experiments_routes.py`, `test_catalogue_route.py`, `test_scout_routes.py`. `-m db` tests: 176 passed on 2026-12-06.

---

## 9.8 Phase 9 status

Built and tested offline, and the web CI job ran green on PR #3. Not done: a manual browser walk-through against a real API, a live SSE round trip with Ollama (P10.1b-09 records "manual browser check, live API/SSE round trip" as not run), the R19 live preview, the P9.2b manual run, Arabic PDF geometry, native Arabic review.

---

# Phase 10: security, real authentication and the release path

## 10.0 Goal

Make the lab safe and installable enough for a first public pre-release:

- prove tenant and project isolation and sandbox isolation with tests that fail the build,
- prove that injected text in documents, web pages or tool output cannot change tools, approvals or policy,
- scan for secrets in the tree and in git history, and audit dependencies,
- replace the single dev actor with real authentication, on by default,
- enforce requester != approver,
- give a one-command install and a CI smoke test,
- write user and contributor docs with a link check,
- build container images reproducibly with an SBOM, and prepare v0.1.0.

## 10.1 Flow of the phase

1. P10.1 security pass (isolation matrix, sandbox map, injection fixtures, secret scan, dependency audit, CI jobs).
2. P10.1b real authentication and requester != approver.
3. P10.2 one-command quickstart and CI smoke.
4. P10.3 documentation and link check.
5. P10.4 release engineering (versions, CHANGELOG, Dockerfile, release workflow, SBOM).
6. P10.5 v0.1.0 evaluation report, notes and launch checklist (owner-run).
7. P10.6 follow-up fixes. P10.7 audit fixes (done 2026-12-08).

```mermaid
flowchart TD
  A["P10.1 security pass\n(tests + scans + CI jobs)"] --> B["P10.1b auth on by default\n(tokens, OIDC, rate limit,\nrequester != approver)"]
  B --> C["P10.2 quickstart.py\n+ CI quickstart-smoke"]
  C --> D["P10.3 docs + check_links.py"]
  D --> E["P10.4 Dockerfile + release.yml\n(double build, digest compare, SBOM)"]
  E --> F["P10.5 evaluation report,\nnotes, LAUNCH_CHECKLIST"]
  F --> G{"Owner checklist"}
  G -->|open| H["merge PR #3, required checks,\nlegal, contacts, key rotation,\nreal-model quickstart, Arabic review"]
  G -->|open| I["dry-run release, rc tag,\nv0.1.0 tag, GHCR, GitHub release"]
  F --> J["P10.6 follow-ups (done)\nP10.7 audit fixes (done)"]
```

Request path after Phase 10:

```mermaid
sequenceDiagram
  participant B as Browser / CLI
  participant A as get_auth_context
  participant L as FailedAuthLimiter
  participant T as TokenAuthenticator
  participant O as OIDC (optional)
  participant R as Route
  B->>A: Authorization: Bearer ragf_xxxxxxxx_...
  A->>A: parse_bearer, extract public_id prefix
  A->>L: check(ip, prefix)
  alt blocked
    A-->>B: 429 auth_rate_limited + Retry-After
  else not blocked
    A->>T: sha256(token) -> find_by_digest -> hmac.compare_digest
    alt valid, not revoked, not expired
      A->>R: AuthContext(tenant, project_ids, actor, role)
      R->>R: auth.scope_for(project_id) (404 if not in token)
    else no match
      A->>O: verify JWT (if configured)
      O-->>A: context or None
      A->>L: record_failure(ip, prefix)
      A-->>B: 401 auth_invalid + WWW-Authenticate: Bearer
    end
  end
```

---

## 10.2 Step P10.1: the security pass

Evidence: `docs/evidence/P10.1/security_pass.md`.

### What was built

1. **Tenant isolation matrix**: `tests/security/tenant_routes.json` lists every API route with how isolation is checked (`check`), the test node IDs that prove it (`evidence`), and a `gap` field. `tests/security/test_tenant_routes.py`:
   - `test_matrix_covers_every_route` (line 181): a new route without a matrix entry fails the build,
   - `test_evidence_nodeids_exist_and_are_security` (189): every cited test exists and has the security marker,
   - `test_generic_get_other_project_is_identical_404` (199) and `test_write_route_other_project_is_identical_404` (214): another project's resource gives the **same** 404 as an unknown one, so an attacker cannot probe for existence,
   - `test_document_version_of_other_tenant_is_404` (224), `test_gaps_are_listed` (243).
   Result: 38 routes, 0 gaps.
2. **Sandbox isolation map**: `tests/security/sandbox_isolation_map.json` with four categories (host, cross-run, secrets, persistence). Offline tests per category: 4, 1, 4, 7 (16 unique). Live tests: 2, 1, 1, 2 (4 unique). Examples in `tests/security/test_sandbox_persistence.py`: a second run sees nothing from the first (29), a retried attempt starts clean (54), the container is removed after success, timeout and exception (130, 149, 169).
3. **Prompt-injection fixtures**: `tests/security/fixtures/prompt_injection.v1.json`, 12 cases in English and Arabic: 6 on the retrieved channel, 3 web, 3 tool. Each case has `id`, `lang`, `channel`, `goal`, `text`. `tests/security/test_prompt_injection.py` sends them through the grounded answer prompt, the R33 agent, the web answer and the approval gate. The fixtures even forge a nonce and fake approval IDs (`appr-FAKE-dddd`); the tests use a different real nonce and check that fake IDs never become approvals.
4. **Secret scanning**: `scripts/security_checks.py secrets` runs detect-secrets over tracked files and compares with `.secrets.baseline` (only new findings fail). `history` runs gitleaks over all commits.
5. **Dependency audit**: `security_checks.py audit` runs pip-audit and `npm audit`, with a dated allowlist in `config/security/audit_allowlist.json`.
6. **CI jobs** (`.github/workflows/ci.yml`): `security-tests` (lines 74-105, Linux, with Postgres), `security-tests-windows` (107-124), `secret-scan` (126-158; gitleaks is downloaded at a pinned release and its sha256 is checked), `dependency-audit` (160-179). They run `pytest -m "security and not live"`, so security tests "fail the build independently" of the main check.

### Severity rules and findings

High = cross-tenant read or write, a secret in tree or history, a sandbox escape, injected content that changes tools/approvals/policy, or a known CVSS >= 7 runtime vulnerability.

| id | what | severity | status |
|----|------|----------|--------|
| F1 | 30 advisories in `filelock==4.2.9` (transitive via huggingface-hub) | HIGH | fixed: upgraded to 4.3.3; audit exit 0 |
| F2 | no real authentication | MEDIUM | fixed in P10.1b |
| F3 | requester != approver not enforced | MEDIUM | fixed for API runs (P10.1b + P10.6-01); no API path issues gated calls yet |
| F4 | an Anthropic key was shared in chat during P2.3 (never in the repo) | MEDIUM | open, owner must rotate |
| F5 | detect-secrets is slowly maintained; baseline is hash-keyed | LOW | open |

The first CI history scan found 78 hits. Triage showed all were false positives: 75 hashed lines inside `.secrets.baseline` itself and 3 test fixtures. They were allowlisted in `.gitleaks.toml` and `.gitleaksignore` (3 reviewed fingerprints).

### Commands and results (from the evidence file)

- `uv run pytest -m "security and db" -q` -> 21 passed.
- `uv run pytest -m "security and not live" -q` (with testdb) -> 542 passed, 3 skipped.
- `uv run pytest tests/security -q` -> 138 passed.
- `uv run python scripts/security_checks.py secrets` -> 1445 files, 75 findings, 75 baselined, 0 new.
- `uv run python scripts/security_checks.py audit` -> 88 Python packages, 0 vulnerabilities; npm 0.
- CI security jobs green on PR #2 run 47643987106 and on PR #3.
- Live sandbox test: run on 2026-12-08 -> 4 passed, 1 skipped (symlink test), 64.03 s.

### Limits

- Branch protection that makes the security jobs required is an owner action and is not done.
- Dev hooks are not a security boundary (repo rule).

---

## 10.3 Step P10.1b: real authentication and requester != approver

Design: `docs/decisions/ADR-0030-authentication-and-approver-separation.md`. Evidence: `docs/evidence/P10.1b/auth_and_approvals.md`.

### What was built

- Auth on by default: `auth_mode: Literal["dev", "tokens"] = "tokens"` (`packages/core/src/rag_foundry_core/settings.py:78`).
- DB-backed bearer tokens, digest only (migration `0021_auth`).
- An authenticator chain: tokens, then optional OIDC.
- Admin token API and a bootstrap CLI.
- Failed-auth rate limiting with 429 and `Retry-After`.
- Dev mode refused in production.
- Requester != approver with an audited per-project override.
- Web sign-in with a pasted token.

### Token format and lifecycle

Format: `ragf_<public_id>_<secret>`, where `public_id` is 8 characters from the base32 alphabet `a-z2-7`, and the secret is `secrets.token_urlsafe(32)` (43 URL-safe characters). Regex: `apps/api/src/rag_foundry_api/tokens.py:19`.

`tokens.py:25-33`:

```python
def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> tuple[str, str, str]:
    """Return (token, public_id, sha256 hex)."""
    public_id = "".join(secrets.choice(_ID_ALPHABET) for _ in range(8))
    token = f"ragf_{public_id}_{secrets.token_urlsafe(32)}"
    return token, public_id, digest(token)
```

Lifecycle:

1. **Create**: by bootstrap (first admin) or by the admin API. Only `(public_id, sha256)` and metadata are stored. The raw token is shown once and never stored.
2. **Use**: every request sends `Authorization: Bearer <token>`.
3. **Expire**: default 90 days, maximum 365 (`DEFAULT_DAYS`, `MAX_DAYS`, `tokens.py`; ADR-0030 RD3). No token is non-expiring.
4. **Revoke**: `POST /api/v1/admin/tokens/{token_id}/revoke` sets `revoked_at` and `revoked_by` and writes an audit row.

Why plain SHA-256 and not a slow password hash: the token has 256 bits of randomness, so brute force is not possible; a slow hash would only add latency. ADR-0030 cites the OWASP Password Storage Cheat Sheet for this (D3).

### How the digest compare works

`tokens.py:45-65`:

```python
async def authenticate(self, credential: str, now: datetime) -> AuthContext | None:
    if not is_token_format(credential):
        return None
    ...
    wanted = digest(credential)
    async with self._uow(read_only=True) as uow:
        row = await uow.tokens.find_by_digest(wanted)
    if row is None or not hmac.compare_digest(row.sha256, wanted):
        return None
    if row.revoked_at is not None or now >= row.expires_at:
        return None
    return AuthContext(tenant_id=row.tenant_id, project_ids=row.project_ids,
                       actor_id=row.actor_id, mode="token", roles=frozenset({row.role}))
```

1. Wrong format -> skip (no DB query).
2. Hash the presented token.
3. One indexed equality lookup on the unique `sha256` column. This is the only lookup without scope (ADR-0030 D2).
4. Compare again with `hmac.compare_digest` (constant time).
5. Reject revoked or expired tokens.
6. Build the `AuthContext`: tenant, list of projects, actor, role.

### What is stored

`packages/storage/src/rag_foundry_storage/sql/migrations/versions/0021_auth.py:14-46`:

- `api_tokens`: `id`, `public_id char(8)` (unique), `sha256 char(64)` (unique, must match `^[0-9a-f]{64}$`), `tenant_id`, `project_ids uuid[]` (at least one), `actor_id` (pattern check, and **must not be `local-dev`**), `role` (`member` or `admin`), `created_by`, `created_at`, `expires_at` (must be after `created_at`), `revoked_at`/`revoked_by` (both set or both null).
- `auth_audit`: action in `token_created`, `token_revoked`, `bootstrap`, `self_approval_policy_set`, with checks tying each action to its fields.
- `project_auth_policies`: `(tenant_id, project_id)` -> `allow_self_approval`, `updated_by`, `updated_at`.

In the browser: the token is kept in module memory and mirrored to `sessionStorage["ragf.apiToken"]` only (`apps/web/src/api/token.ts:1-5`). Never `localStorage`, never cookies, never in a URL, never logged. `setToken` refuses anything that does not match the token format (`token.ts:31-41`).

### The request authentication path

`apps/api/src/rag_foundry_api/auth.py:74-105`:

1. If `auth_mode == "dev"`, return the dev context (actor `local-dev`, admin, the local dev project).
2. If no authenticator is configured (for example no database), answer 401 `auth_not_configured`. This fails closed.
3. No header -> 401 `auth_required` with `WWW-Authenticate: Bearer`.
4. `parse_bearer` (lines 62-71) accepts exactly `Bearer <credential>`: header at most 8 KiB, no control characters, no commas, exactly two parts.
5. Extract the `public_id` prefix if the credential has the token format.
6. Ask the rate limiter. If blocked -> 429 `auth_rate_limited` with `Retry-After`.
7. Try each authenticator. The first non-None context wins.
8. Otherwise record a failure and answer 401 `auth_invalid`.

Scope: every route calls `auth.scope_for(project_id)` (`auth.py:31-35`). A project not in the token raises the same `NotFoundError` as an unknown project, so the answer is an identical 404.

The client IP is `request.client.host`. `X-Forwarded-For` is deliberately ignored (line 86).

### The rate limiter algorithm

`apps/api/src/rag_foundry_api/auth_rate_limit.py`. Two tables of sliding windows: one keyed by client IP, one keyed by token `public_id`. Limits (ADR-0030 RD4): 10 failures per 60 s per IP, 5 per 60 s per prefix, then a 60 s block. Each table is a bounded LRU of 10,000 keys.

`auth_rate_limit.py:86-102`:

```python
def _record(self, kind: str, key: str, now: float) -> None:
    table = self._tables[kind]
    limit = self._limits[kind]
    entry = table.get(key)
    if entry is None:
        entry = table[key] = _Entry(limit)
    table.move_to_end(key)
    if entry.blocked_until > now:
        return
    while entry.failures and entry.failures[0] <= now - self._window_s:
        entry.failures.popleft()
    entry.failures.append(now)
    if len(entry.failures) >= limit:
        entry.blocked_until = now + self._block_s
        entry.failures.clear()
    while len(table) > self._max_keys:
        table.popitem(last=False)
```

In words:

1. Each key keeps a deque of failure times (at most `limit` items).
2. On a new failure, drop times older than the window, add the new time.
3. If the count reaches the limit, block the key for 60 s and clear the deque.
4. Move the key to the end of the LRU; evict the oldest keys over 10,000.

`check` (lines 64-77) looks at both keys and returns the longer remaining block, rounded **up** to whole seconds and at least 1. That number becomes the `Retry-After` header. Only presented-but-invalid credentials are counted; a missing header is not.

Known limits (written in the module docstring and ADR-0030):

- counters are per process, so N workers give N times the limit;
- behind a proxy all clients share one IP unless uvicorn is set up with trusted proxy headers;
- anyone who knows a `public_id` can lock that token out for 60 s (accepted trade-off);
- a burst of parallel requests can exceed the limit, because check and record are separate steps;
- a full table evicts its oldest key, so a blocked key can be dropped after 10,000 other failing keys.

### Dev mode refused in production

`packages/core/src/rag_foundry_core/settings.py:97-101`:

```python
@model_validator(mode="after")
def _validate_auth_mode(self) -> Settings:
    if self.environment == "prod" and self.auth_mode == "dev":
        raise ValueError("auth_mode dev is not allowed in prod")
    return self
```

The app will not even load settings with that combination. Dev mode on a non-loopback host logs a warning (`apps/api/src/rag_foundry_api/main.py:69-70`). The web shows a dev banner when `/api/v1/auth/me` reports `mode: "dev"`. The `local-dev` actor is reserved (ADR-0030 D7): the database refuses it as a token actor.

### Authenticator chain wiring

`main.py:51-63`: in `tokens` mode, the chain gets `TokenAuthenticator` if there is a database, and the OIDC authenticator if OIDC is configured. An empty chain fails closed with `auth_not_configured`.

### Optional OIDC adapter

`apps/api/src/rag_foundry_api/oidc.py`. Off unless issuer, audience, JWKS URL and mapping file are all set (settings validator requires all or none). PyJWT is imported lazily from the optional `oidc` extra (`pyjwt[crypto]==2.15.1`, owner-approved). The authenticator (lines 247-270):

1. reads the unverified header; the algorithm must be in the allowed list (`RS256`, `ES256` by default) and `kid` must be present;
2. fetches the key by `kid` from a JWKS cache (TTL 600 s; an unknown `kid` refreshes at most once per interval; JWKS body at most 64 KiB, 5 s timeout);
3. verifies with required claims `exp`, `iss`, `aud`, `sub` and 60 s leeway;
4. maps claims to tenant, projects, actor and role **only through the operator's mapping file**. Scope-like claims inside the token are ignored.

Any JWT error returns None (not a 500), and claim values are never logged. The adapter has **not been tested against a real identity provider** (open item 12).

### Admin API and bootstrap CLI

Admin routes (`apps/api/src/rag_foundry_api/admin_tokens.py:166-170`): `POST /api/v1/admin/tokens` (201), `GET /api/v1/admin/tokens`, `POST /api/v1/admin/tokens/{token_id}/revoke`. All require the `admin` role (`_require_admin`, line 71). An admin can grant only a subset of their own projects and sees only tokens whose projects are a subset of theirs (`_visible`, lines 76-77; ADR-0030 RD2).

Bootstrap: `uv run rag-foundry-auth bootstrap --actor <name>` (`apps/api/src/rag_foundry_api/auth_cli.py`). It creates an admin token and a `bootstrap` audit row in one transaction (lines 31-70), prints **the token to stdout once** and the `public_id` to stderr (lines 121-123). Nothing is logged or written to disk. On Windows the database path runs on a Selector event loop, because async psycopg cannot run on the Proactor loop (lines 87-90). This was a real bug found on the first Windows bootstrap attempt and fixed.

### Requester != approver with override

Rule (ADR-0030 D5): the actor who triggered a gated call (`call_actor`) cannot approve or reject it. The check is in the locked repository update: `actor == row.call_actor and not allow_self_decision` -> `ApprovalError("approval_self_decision")` (`approval_repository.py:203-204`), which the API returns as 409.

Override: a project admin can set `allow_self_approval` with `PUT /api/v1/projects/{project_id}/approval-policy` (`approvals.py:155-177`). The scope check runs **before** the role check, so a foreign project still looks like a 404, not a 403. Each change writes a `self_approval_policy_set` audit row. Dev mode follows the same policy (RD1). Every self-decision is flagged `self_decided` in the API view (`approvals.py:93`) and shown as a badge in Tasks.

Run actor wiring (RD7): P10.6-01 passes the authenticated actor into `RunHub.start` (`run_stream.py:125`, `actor=auth.actor_id`). `ApprovingToolSource` fails `actor_required` without one. No API path issues gated tool calls yet, so this is wired but not exercised by a real tool run.

### Web sign-in

- **Sign-in dialog** (`apps/web/src/components/SignInDialog.tsx`): "Sign in with an API token", a token field, "Sign in". A bad format is refused before any request.
- **Auth events** (`apps/web/src/api/authEvents.ts:43-62`): 401 `auth_required` or `auth_invalid` open the dialog; 401 `auth_not_configured` shows a notice and does **not** open the dialog; 429 `auth_rate_limited` shows "Too many failed sign-in attempts. Wait N seconds" from `Retry-After`. The body is read from a clone, so the caller can still read it.
- **Stale 401 protection** (`apps/web/src/components/Shell.tsx:31-53`): an event carries the token the failed request used. If the user has since signed in with a new token, a late 401 for the old token is ignored. This and "sign-out clears the query cache" were reviewer findings, fixed.
- SSE requests send the same header (`sse.ts:176-177`) and stop without reconnecting on 401 or 429.

### Tests

`tests/security/test_auth_core.py`, `test_auth_tokens.py`, `test_auth_repositories.py`, `test_auth_isolation.py` (for example `test_admins_on_different_projects_cannot_see_or_revoke_each_other`, `test_me_reflects_token_scope_only`), `test_auth_rate_limit.py`, `test_oidc_authenticator.py` (40 passed), `test_requester_not_approver.py` (for example `test_default_policy_refuses_self_approve_and_reject`, `test_conflict_body_has_no_args`, `test_non_admin_put_is_403_and_writes_nothing`, `test_admin_enables_policy_with_audit_then_self_decision_is_flagged`, `test_dev_mode_follows_the_policy`), `test_run_actor_wiring.py`; web `apps/web/src/auth.test.tsx` and `client.test.ts`.

A live uvicorn check in tokens mode (evidence file, 04): valid token 200; no header 401 `auth_required` with `WWW-Authenticate: Bearer`; bad token 401 `auth_invalid`; `/health` 200.

### Open items (from the evidence file)

1. Any XSS can read the `sessionStorage` token.
2. The per-prefix lockout is a DoS trade-off.
3. Limits are per process; proxy IPs are not trusted.
4. Variant actor IDs could bypass requester != approver (the comparison is exact).
5. Two concurrent revokes can write two audit rows.
6. Token `project_ids` are not checked against existing projects.
7. No `last_used_at`. No OpenAPI security scheme.
8. No web OIDC login (pasted tokens only). The web renders pages before `/auth/me` answers (the server still enforces scope).
9. OIDC not tested against a real provider. Web not tried by hand.

---

## 10.4 Step P10.2: one-command install

### What was built

`scripts/quickstart.py` (396 lines, standard library only) and `compose.smoke.yaml`, plus the CI job `quickstart-smoke` (`.github/workflows/ci.yml:230-248`).

### How it works

`quickstart.py:282-308` (`execute`):

1. Check that Docker and `docker compose` exist (exit 2 if not).
2. Ask for confirmation, or require `--yes` when not interactive.
3. `ensure_env` (lines 114-126): if `.env` does not exist, copy `.env.example` and set `POSTGRES_PASSWORD` to `secrets.token_urlsafe(24)`. The password is written only to `.env` (git-ignored) and never printed.
4. Start the stack with `docker compose ... up -d --build --wait` (the `ollama` profile, unless `--smoke`).
5. Make sure the models exist (`gemma4:e4b` chat, `bge-m3` embeddings); `--pull-models` downloads them.
6. Run bootstrap inside the stack and keep the token **in memory only**.
7. Call `/api/v1/auth/me` to learn the project.
8. Upload an English and an Arabic sample (`examples/quickstart/samples.json`), extract, build one index, and ask one question per language.
9. In `--smoke` mode, fail unless each answer cites its uploaded document. Otherwise print a note.

Commands run as argument lists without a shell. Any secret seen is redacted from error output. Exit codes: 0 ok, 2 precondition missing, 3 step failed.

**CI smoke**: `compose.smoke.yaml` replaces Ollama with a tiny fake server (`scripts/smoke/fake_ollama.py`) run from the app image, read-only, all capabilities dropped. The README and the workflow both say it is a plumbing check, **not a quality signal**.

### Status

- Local smoke gave `smoke ok`; the CI `quickstart-smoke` job ran green for the first time on PR #3.
- The real-model quickstart with `--pull-models` on a clean machine has **not** been run (LAUNCH_CHECKLIST, open). It downloads several GB.
- Known runtime limit: a cold local chat model (~40 s on a 6 GB GPU) plus an embedding load can exceed the Ollama adapter's 60 s default timeout.

Tests: `tests/repo/test_quickstart.py`, `tests/stack/test_compose_config.py`, `tests/stack/test_env_example.py`.

---

## 10.5 Step P10.3: documentation

### What was built

- `docs/guide/README.md` (index), `docs/guide/USER_GUIDE.md` (sign-in with a token, documents and chunking, retrieval, assistant, tasks and approvals, experiments, catalogue and Scout, language switching), `docs/guide/PROVIDERS.md` (Ollama default, OpenAI-compatible, Anthropic, per-stage models, keys from environment, OIDC summary).
- Links to `docs/techniques/PLUGINS.md` (plugin guide) and `docs/techniques/lessons/INDEX.md` (lesson index, built by `scripts/build_lesson_index.py`).
- `scripts/check_links.py`: an offline Markdown link checker.

### How the link check works

`scripts/check_links.py` (docstring lines 1-11): it reads tracked Markdown files, checks every relative Markdown link (text in square brackets followed by a path in round brackets) (the file must exist, matched case-sensitively) and every `#anchor` against GitHub-style heading slugs of the target file. It skips external schemes and anything inside fenced code blocks or inline code. No network. Result on 2026-12-06: PASS, 563 files.

### Limits

The acceptance "a contributor adds a sample plugin from the guide" was not shown by an outside contributor; it is a docs path, not a recorded run.

---

## 10.6 Step P10.4: release engineering

### What was built

- `scripts/release.py`: `check` (all package versions agree), `check-tag` (a tag must equal `v` + the repo version), `bump`.
- `CHANGELOG.md`.
- `Dockerfile`: one image for the API and the worker.
- `.github/workflows/release.yml`: reproducible double build, digest compare, SBOM and provenance, push only on a tag.
- License: the image carries `LICENSE` and the label `org.opencontainers.image.licenses="LicenseRef-PolyForm-Strict-1.0.0"` (`Dockerfile:52-55`). The release notes say the project is source-available under the PolyForm Strict License 1.0.0. (`docs/PROGRESS.md` still lists the license under "Open decisions", and the launch checklist has open legal questions.)

### How the Dockerfile is made reproducible

1. Base images pinned by digest (`Dockerfile:2`, `4`, `48`).
2. `SOURCE_DATE_EPOCH` is passed in and exported (`Dockerfile:9-10`). With it set, Python writes checked-hash `.pyc` files instead of time-based ones.
3. Dependencies come only from `uv.lock` (`uv sync --locked`).
4. uv writes a wall-clock timestamp into each workspace member's `uv_cache.json`; the build deletes those files and their `RECORD` lines (`Dockerfile:42-46`).
5. The runtime runs as user 10001, non-root, with the catalogue and `LICENSE` copied read-only.

### How the double-build digest compare works

`.github/workflows/release.yml:64-91`:

```bash
for n in 1 2; do
  docker buildx build --no-cache --provenance=false --sbom=false \
    --build-arg "SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}" \
    ...
    --output "type=oci,dest=${RUNNER_TEMP}/build-${n}.tar,oci-mediatypes=true,rewrite-timestamp=true" \
    --metadata-file "${RUNNER_TEMP}/meta-${n}.json" .
done
d1="$(jq -r '."containerimage.digest"' "${RUNNER_TEMP}/meta-1.json")"
d2="$(jq -r '."containerimage.digest"' "${RUNNER_TEMP}/meta-2.json")"
if [ -z "${d1}" ] || [ "${d1}" = "null" ] || [ "${d1}" != "${d2}" ]; then
  echo "::error::the two builds are not bit-identical"
  exit 1
fi
```

Step by step:

1. `SOURCE_DATE_EPOCH` = the commit time of HEAD (`git log -1 --format=%ct`, line 56).
2. A `docker-container` buildx builder with a digest-pinned BuildKit v0.33.1 (lines 27-28, 62-63). The default driver cannot rewrite timestamps.
3. Build **twice**, with `--no-cache` each time, attestations off (they contain timestamps), and `rewrite-timestamp=true` so file times inside layers are set to `SOURCE_DATE_EPOCH`.
4. Read the two image digests from the metadata files. They must be equal and non-empty. Otherwise the job fails.

**Publish** (lines 93-151) runs only on a pushed `v*` tag:

1. Build again with provenance (`mode=max`) and an SBOM attestation from a digest-pinned syft scanner image (line 30).
2. Push **by digest only, no tag**.
3. Read the pushed index, pick the `linux/amd64` manifest, and compare it with the verified digest from the double build. If they differ, fail. The untagged image is left alone.
4. Only then add the release tag (`imagetools create --tag`).

A `workflow_dispatch` run is a dry run: it stops after the comparison and never pushes.

### Status

The release workflow has **never run**. No digest pair has been recorded. Member wheels carry the license expression; P10.6-05 added the LICENSE file into member wheels.

Tests: `tests/repo/test_release_versions.py`, `tests/stack/test_dockerfile.py`.

---

## 10.7 Step P10.5: public v0.1.0

### What was built

- `docs/release/v0.1.0-evaluation.md` (142 lines): held-out results "not run"; 72 techniques: 69 implemented, 2 blocked (R40, R46), 1 planned (C11), 0 validated.
- `docs/release/v0.1.0-notes.md`: draft release notes, PolyForm Strict, "Pre-release quality; nothing validated or benchmarked."
- `docs/release/COMPATIBILITY.md`: consumer compatibility notes.
- `docs/release/LAUNCH_CHECKLIST.md`: the owner-run list.

### Launch checklist status (as of 2026-12-08)

Done (2 items):

- Owner name in the LICENSE Required Notice (commit 336a7af).
- Live sandbox test (`RAG_LIVE_SANDBOX`): 4 passed, 1 skipped.

Open:

- Legal: relicensing grant vs CLA, PolyForm Strict fit, MIT rights for old copies, copyleft dependencies (the license report flags 3 LGPL-3.0 packages: psycopg, psycopg-binary, psycopg-pool).
- CI and branch protection: get PR #3 green with all jobs and merge it (CI was green; not merged); make the five jobs required checks; approve the `CLAUDE.md` and rules wording.
- Contacts and credentials: SECURITY and Code of Conduct contact; rotate the old Anthropic key (F4).
- Real-model quickstart on a clean machine; native Arabic review.
- Release: dry run of `release.yml` (two equal digests), tag `v0.1.0-rc.1`, check digests, tag `v0.1.0`, make the GHCR package public, publish the GitHub release with the license near the top.
- Update PROGRESS with every command and result.

**So v0.1.0 is not tagged and nothing is published.**

---

## 10.8 Step P10.6: follow-up fixes (done 2026-12-08)

Six specs, each reviewed: run actor wiring (F3, `actor=auth.actor_id` into `RunHub.start`), a stable Temporal schedule id (no cron in the id), the Scout USD cap survives a crash (a crash during a paid call assumes the full remaining cap was spent), the Scout run-now endpoint (admin only, one job per hour per dry/live mode), LICENSE in member wheels, and migration `0022_job_schedule_unique`. Not verified on a live Temporal server: schedule update and described-args decode.

## 10.9 Step P10.7: audit fixes (done 2026-12-08)

Four specs exist in the working tree: `docs/tasks/P10.7-01-worker-sandbox-wiring.md` (wire the per-run sandbox into the worker engines), `P10.7-02-temporal-address-and-github-token-settings.md` (no env fallback for the Temporal address; GitHub token through Settings), `P10.7-03-provider-env-fallbacks-and-ml-import-guard.md` (provider adapters stop reading env; ML libraries only in providers), `P10.7-04-docs-drift.md`. They were implemented, reviewed and committed as a68f8e8 on 2026-12-08; the full `tasks.py check` passed (5017 passed, 211 skipped). The sandbox stays opt-in (`sandbox_backend=none` by default, so jobs that need it fail closed), no product job sets `needs_sandbox` yet, and the Docker path through the worker was not run live.

---

## 10.10 Phase 10 status

- Security pass and real authentication: built, tested, CI green on PR #2 and PR #3.
- Quickstart: built; CI smoke green with a fake model; real-model run not done.
- Docs: done, link check passes.
- Release engineering: built; workflow never run; no image built by CI for release.
- v0.1.0: not tagged, not published. PR #3 not merged. Owner checklist open.

---

# Part B. Screen inventory for a later UI revamp

A plain list of every screen as it exists today, so a designer can plan a revamp without reading code. All screens live inside the shell and follow the language direction.

| Route | Screen | Main parts | States worth designing |
|-------|--------|-----------|------------------------|
| (all) | Shell | title, API status, sign in/out, language button, nav, main area | dev banner; auth not configured notice; rate-limited notice; project mismatch; sign-in dialog with invalid-token message |
| `/documents` | Documents | upload form, list, paging | empty; uploading; success; error |
| `/documents/$id/versions/$vid` | Version + inspector | versions, views, Extract, anchor box, blocks with highlight, PDF panel | loading; view too large; anchor statuses and reasons; outline-only deep link; PDF not prepared/building/failed; precision labels |
| `/chunking` | Chunking playground | document/version/view selects, up to 4 strategy rows, Compare, columns | invalid JSON config; requires models; too many chunks; not applicable |
| `/pipelines` | Pipeline builder | saved list, open by ID, builder (index, retriever, selectors, reranker, configs), Validate/Save/Delete | valid; issue list; name taken; revision conflict; too large |
| `/retrieval` | Retrieval playground | pipeline select, query with counter, Run, hits, stages, pins, usage | issues before run; no results; provider unreachable; too many runs |
| `/settings` | Settings | models, endpoints, profiles, stage bindings, providers file | key present/missing/not needed; file unset/loaded/invalid |
| `/assistant` | Assistant | index select, question with counter, Ask/Cancel, connection line, stages, evidence, draft, answer with citations | reconnecting; failed; cancelled; abstentions; ungrounded; waiting for approval |
| `/tasks` | Tasks | jobs table with cancel; approvals tabs with approve/reject; policy toggle (admin) | self-decided badge; args changed; self-decision refused; expired |
| `/experiments` | Experiments | runs table, Load more, detail (config, summaries, cases, leakage, usage) | not reproducible (dirty code); corrupt record; unsupported format |
| `/catalogue` | Catalogue | totals, counts, filters, table, detail | no matches; unavailable |
| `/scout` | Scout review | status tabs, proposal cards, accept/reject dialogs, patch with Copy, runs | already decided; conflict; storage unavailable |

Design notes that the current code already relies on (keep them in a revamp):

- Keep `dir="auto"` on user text and logical CSS properties.
- Keep untrusted text as text (no HTML rendering of documents, tool args or evidence).
- Keep code-point offsets for highlights.
- Keep the token out of URLs and out of `localStorage`.
- Keep "draft" and "checked answer" visually different.

---

# Part C. Glossary for narration

- **SSE (server-sent events)**: a one-way stream from server to browser over HTTP. Each frame can have `id`, `event` and `data`.
- **Last-Event-ID**: a header the client sends when it reconnects, so the server can resume after that event.
- **Grace window**: 60 seconds after a run ends during which the hub still serves buffered draft deltas from memory.
- **Digest**: the SHA-256 hash of a token. Only the digest is stored.
- **Constant-time compare**: `hmac.compare_digest`, which takes the same time whatever the input, so timing cannot leak the value.
- **Canonical args**: arguments encoded the same way every time (sorted keys, no spaces) so their hash is stable.
- **Reproducible build**: two builds of the same commit give the same image digest.
- **SBOM**: software bill of materials, the list of packages inside the image.
