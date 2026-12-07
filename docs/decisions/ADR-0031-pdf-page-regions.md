# ADR-0031: PDF page pictures and anchor regions

Date: 2026-12-07
Status: Accepted (2026-12-07)

Accepted by the owner in chat on 2026-12-07, as proposed. Owner decisions that day: worker-only rendering, precision rules, limits of 300 pages, scale 1.5 and 4,000,000 pixels per page, page pictures built only on user click, and the new `pdf_page_sets` table migration.

## Context
ADR-0010 D8 gives PDFs one text block per page with no geometry. ADR-0011 D6 deferred PDF regions until before P9.2. `SOURCE_ANCHORS_AND_MEDIA.md` section 2 requires that regions are normalized rectangles in the stored upright page view, with a transform back to the original PDF, and that no precision is invented. This ADR closes the ADR-0011 D6 deferral. It records the design only. Nothing here is implemented or tested yet.

## Decision
- D1 Source. Character boxes come from PDFium through the locked `pypdfium2==5.14.0`. The calls are `PdfTextPage.get_charbox`, the raw `FPDFText_GetTextIndexFromCharIndex` and `FPDFText_GetCharIndexFromTextIndex`, `PdfPage.get_rotation` and `get_bbox`, and the raw `FPDF_PageToDevice`. No new dependency. License from the installed package METADATA: BSD-3-Clause, Apache-2.0, plus the bundled PDFium licenses. Each page set records the PDFium build from `pypdfium2.version.PDFIUM_INFO`.
- D2 Worker only. Rendering and geometry run in a worker job (`pdf_pages.build`), never in the API process (keeps ADR-0010 D4). The API only serves stored objects and runs pure arithmetic. `PageGeometry`, its JSON codec and `regions_for` live in `page_regions.py`, which does not import pypdfium2, so the API never loads PDFium.
- D3 Pinning. A page set belongs to exactly one extraction view and uses `geometry_scheme = "pdf-charbox-v1"`. The job refuses with `geometry_view_mismatch` if the view's `extractor_version` differs from the running extractor, or if re-reading the PDF does not reproduce the view's canonical text exactly.
- D4 Storage. Each page has a PNG and a geometry JSON file, plus a manifest, all in the object store. Keys come from `store.key_for(scope, sha)`, which is scoped and content-addressed. One row per view goes in the new table `pdf_page_sets`, migration `0023_pdf_page_sets`, with `down_revision "0022_job_schedule_unique"`. P10.6-06 adds that revision first.
- D5 Coordinates. Regions are integers in [0, 100000] in the upright displayed page, with a top-left origin, the same as `page.render(rotation=0)`. The API returns `page_view` (rotation, bbox in PDF points, width and height) as the transform back to the PDF.
- D6 Precision.
  - `exact_region` only if (a) the canonical-to-raw mapping is exact for every selected non-space code point, (b) each of those code points has a box, and (c) no unselected character lies inside a region. "Inside a region" means the centre of that unselected character's box falls inside the region rectangle.
  - Otherwise the result is `approximate_region`, with a reason.
  - `page_only` if no selected character has a box.
  - Never invent coordinates or a confidence number.
- D7 Contracts. `SourceAnchor` v1 and resolve stay unchanged (ADR-0011 D5). A new additive `anchors:regions` request and response, v1.0.
- D8 Browser. Page pictures come only from this API, with bearer auth, fetched as a blob and shown through a `blob:` URL. No CDN, no pdf.js download, no outside service. A build starts only when the user asks for it.
- D9 Limits. 300 pages per page set, render scale 1.5, and 4,000,000 pixels per page.

## Known gaps
- Arabic and RTL PDF geometry is untested. The Standard-14 fonts cannot show Arabic. A font-embedded fixture needs an owner-approved font file.
- No OCR. Scanned pages have no boxes, so they are `page_only`.
- No subprocess isolation. PDFium runs in-process in the worker, so a native crash or hang can take the worker down. This is the same gap as ADR-0010 D4.
- Deletion. The `pdf_page_sets` foreign key uses the same composite scoped key without `ON DELETE` as `index_version_views`. A view that has a page set cannot be deleted until its row is removed. Stored PNG, geometry and manifest objects are not purged with it. Purge is not built.

## C11 follow-up
Character geometry alone does not complete C11. C11 still needs:
- layout blocks (lines grouped into column regions);
- a reading-order decision. The offset map is monotone today, so reordering text needs its own ADR;
- caption detection.

C11 stays `planned`.

## Alternatives
- Render and parse in the API: breaks ADR-0010 D4 and loads PDFium into the API process. Rejected (D2).
- Automatic page-picture build after extraction: adds cost and storage without a user need. Rejected by owner; builds start on click (D8).
- Store regions as chunk or index data: breaks the rule that anchors belong to the immutable view (ADR-0011 D1, D2). Rejected.
- Guess a region when a character has no box: invents precision. Rejected (D6).

## Consequences
- Adds a worker job, a PDFium-based geometry module, object-store page artifacts, a `pdf_page_sets` table and an additive `anchors:regions` contract. Each is a later P9.2b task.
- Regions are shown only when the precision rules allow it. Otherwise the user sees `approximate_region` or `page_only` with a reason.
- Not yet evidenced: the worker job, the table and migration, the API route, the browser view, and any real PDF output.

## Evidence
None yet. This ADR is a design record. Tests for D1-D9 belong to the P9.2b-02..05 tasks.
