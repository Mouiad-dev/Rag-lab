"""Per-page character geometry from PDFium for one pinned extraction view (ADR-0031 D1, D3, D5). Worker side only.

Rebuilds the extractor's page texts, proves they reproduce the view's canonical text, then reads one box per canonical
code point (`pdf-charbox-v1`). A code point gets no box (`-1,-1,-1,-1`) unless its canonical-to-raw mapping is exact and
PDFium returns a box for it; nothing is guessed. Runs under the shared PDFium lock. Errors carry codes only.
"""

import ctypes
import math

from rag_foundry_domain.errors import ExtractionError
from rag_foundry_domain.offsets import OffsetMap

from rag_foundry_ingestion.extract import ExtractionLimits
from rag_foundry_ingestion.extract import pdf as _pdf
from rag_foundry_ingestion.normalize import CANONICAL_V1, apply
from rag_foundry_ingestion.page_regions import NO_BOX, UNIT, PageGeometry
from rag_foundry_ingestion.payload import ExtractionPayload


def _mismatch() -> ExtractionError:
    return ExtractionError("geometry_view_mismatch", "the PDF does not reproduce the extraction view")


def _utf16_offsets(text: str) -> list[int]:
    """UTF-16 code-unit offset of each code point (the unit space of PDFium text indexes)."""
    out: list[int] = []
    pos = 0
    for ch in text:
        out.append(pos)
        pos += 2 if ord(ch) > 0xFFFF else 1
    return out


def _to_device(page, x: float, y: float) -> tuple[int, int] | None:
    dx, dy = ctypes.c_int(), ctypes.c_int()
    ok = _pdf.pdfium_raw.FPDF_PageToDevice(page, 0, 0, UNIT, UNIT, 0, x, y, ctypes.byref(dx), ctypes.byref(dy))
    return (dx.value, dy.value) if ok else None


def _char_box(page, textpage, char_index: int) -> tuple[int, int, int, int] | None:
    try:
        left, bottom, right, top = textpage.get_charbox(char_index)
    except Exception:
        return None
    if not all(math.isfinite(v) for v in (left, bottom, right, top)):
        return None
    a = _to_device(page, left, bottom)
    b = _to_device(page, right, top)
    if a is None or b is None:
        return None
    clamp = lambda v: min(max(v, 0), UNIT)  # noqa: E731
    return (
        clamp(min(a[0], b[0])),
        clamp(min(a[1], b[1])),
        clamp(max(a[0], b[0])),
        clamp(max(a[1], b[1])),
    )


def _first_active_text_index(textpage) -> int | None:
    """Text index of the first active char, the base `get_text_range` output starts at."""
    raw = _pdf.pdfium_raw
    for c in range(textpage.count_chars()):
        t = raw.FPDFText_GetTextIndexFromCharIndex(textpage, c)
        if t != -1:
            return t
    return None


def _page_boxes(
    page,
    textpage,
    text: str,
    canonical_start: int,
    canonical_end: int,
    source_map: OffsetMap,
    orig_page_start: int,
) -> tuple[int, ...]:
    raw = _pdf.pdfium_raw
    base = _first_active_text_index(textpage)
    units = _utf16_offsets(text)
    out: list[int] = []
    for c in range(canonical_start, canonical_end):
        quad = NO_BOX
        r = source_map.to_original(c, c + 1)
        off = r.start - orig_page_start
        if base is not None and r.exact and r.end - r.start == 1 and 0 <= off < len(text):
            char_index = raw.FPDFText_GetCharIndexFromTextIndex(textpage, base + units[off])
            if char_index >= 0:
                ch = text[off]
                got = raw.FPDFText_GetUnicode(textpage, char_index)
                # guard against an index drift: a BMP character must be the one the extractor saw
                if ord(ch) > 0xFFFF or ch == "�" or got == ord(ch):
                    box = _char_box(page, textpage, char_index)
                    if box is not None:
                        quad = box
        out.extend(quad)
    return tuple(out)


def build_page_geometry(pdf: bytes, payload: ExtractionPayload, *, max_pages: int) -> tuple[PageGeometry, ...]:
    """One `PageGeometry` per block of `payload`, in block order. Raises `geometry_view_mismatch` on any drift."""
    if payload.source_space != "pdf_page_text" or payload.extractor_version != _pdf.EXTRACTOR.version:
        raise _mismatch()
    if _pdf.pdfium is None:
        raise ExtractionError("unsupported_extractor", "PDF geometry needs the 'pdf' extra (pypdfium2)")
    pdfium = _pdf.pdfium
    with _pdf._PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(bytes(pdf))
        except Exception:
            raise ExtractionError("pdf_malformed", "the PDF cannot be opened") from None
        try:
            # the view was extracted under its own limits; allow exactly the raw text length it was built from
            max_chars = payload.source_map.o_len + len(_pdf._SEPARATOR) * len(payload.blocks)
            kept = _pdf._read_page_texts(doc, ExtractionLimits(max_chars=max_chars, max_pages=max_pages))
            if len(kept) != len(payload.blocks) or payload.page_starts is None or len(kept) != len(payload.page_starts):
                raise _mismatch()
            if [i for i, _ in kept] != [b.page_index for b in payload.blocks]:
                raise _mismatch()
            raw_text = _pdf._SEPARATOR.join(t for _, t in kept)  # only for the equality check below
            if apply(CANONICAL_V1, raw_text).text != payload.canonical_text:
                raise _mismatch()
            # original space has no separators (the extractor maps them to zero original code points)
            orig_starts: list[int] = []
            run = 0
            for _, t in kept:
                orig_starts.append(run)
                run += len(t)
            if payload.source_map.o_len != run:
                raise _mismatch()
            for i, start in enumerate(payload.page_starts):
                if payload.source_map.to_original(start, start).start != orig_starts[i]:
                    raise _mismatch()
            result: list[PageGeometry] = []
            for i, (index, text) in enumerate(kept):
                block = payload.blocks[i]
                try:
                    page = doc[index]
                except Exception:
                    raise ExtractionError("pdf_malformed", "a page cannot be read") from None
                try:
                    try:
                        textpage = page.get_textpage()
                        try:
                            boxes = _page_boxes(
                                page, textpage, text, block.start, block.end, payload.source_map, orig_starts[i]
                            )
                        finally:
                            textpage.close()
                        rotation = page.get_rotation()
                        bbox = page.get_bbox()
                        width, height = page.get_size()
                    except ExtractionError:
                        raise
                    except Exception:
                        raise ExtractionError("pdf_malformed", "a page cannot be read") from None
                finally:
                    page.close()
                if not all(math.isfinite(v) for v in (*bbox, width, height)) or width <= 0 or height <= 0:
                    raise ExtractionError("page_image_invalid", "a page has an invalid size")
                result.append(
                    PageGeometry(
                        page_index=index,
                        block_id=block.block_id,
                        rotation=rotation,
                        bbox_pt=(bbox[0], bbox[1], bbox[2], bbox[3]),
                        width_pt=width,
                        height_pt=height,
                        boxes=boxes,
                    )
                )
            return tuple(result)
        finally:
            doc.close()
