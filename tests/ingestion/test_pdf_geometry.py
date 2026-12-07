import json
import struct
import subprocess
import sys
import zlib
from dataclasses import replace

import pytest
from _pdf_fixtures import build_positioned_pdf
from rag_foundry_contracts import Precision
from rag_foundry_domain.errors import ExtractionError
from rag_foundry_ingestion.extract import ExtractionLimits
from rag_foundry_ingestion.extract.pdf import EXTRACTOR
from rag_foundry_ingestion.page_images import render_pdf_page
from rag_foundry_ingestion.page_regions import NO_BOX, UNIT, PageGeometry, regions_for
from rag_foundry_ingestion.payload import ExtractionPayload

pytest.importorskip("pypdfium2")
from rag_foundry_ingestion.pdf_geometry import build_page_geometry  # noqa: E402

LINES = [(72, 700, "alpha beta gamma"), (72, 680, "delta epsilon")]


def _payload(pdf: bytes) -> ExtractionPayload:
    r = EXTRACTOR.extract(pdf, text_encoding=None, limits=ExtractionLimits())
    return ExtractionPayload(
        extractor=r.extractor,
        extractor_version=r.extractor_version,
        profile_id=r.profile_id,
        unicode_version=r.unicode_version,
        source_space=r.source_space,
        page_starts=r.page_starts,
        canonical_text=r.canonical_text,
        blocks=r.blocks,
        source_map=r.source_map,
    )


def _geoms(pdf: bytes):
    p = _payload(pdf)
    return p, build_page_geometry(pdf, p, max_pages=10)


def _block_text(p: ExtractionPayload, i: int) -> str:
    b = p.blocks[i]
    return p.canonical_text[b.start : b.end]


def _span(text: str, word: str) -> tuple[int, int]:
    s = text.index(word)
    return s, s + len(word)


def _decode_png(png: bytes) -> tuple[int, int, list[bytes]]:
    pos, idat, width, height = 8, b"", 0, 0
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos : pos + 4])
        kind, data = png[pos + 4 : pos + 8], png[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            width, height = struct.unpack(">II", data[:8])
        elif kind == b"IDAT":
            idat += data
        pos += 12 + length
    raw = zlib.decompress(idat)
    rl = width * 3 + 1
    rows = []
    for y in range(height):
        assert raw[y * rl] == 0
        rows.append(raw[y * rl + 1 : (y + 1) * rl])
    return width, height, rows


def _darkness(rows: list[bytes], x0: int, y0: int, x1: int, y1: int) -> float:
    total = n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            total += 255 - sum(rows[y][x * 3 : x * 3 + 3]) // 3
            n += 1
    return total / n


def _ink_check(pdf: bytes, word: str) -> None:
    p, geoms = _geoms(pdf)
    text = _block_text(p, 0)
    res = regions_for(geoms[0], text, *_span(text, word))
    assert res.precision == Precision.EXACT_REGION and res.regions
    w, h, rows = _decode_png(render_pdf_page(pdf, 0, scale=2.0).png)
    for r in res.regions:  # a rotated page gives one region per glyph (lines are horizontal in the upright view)
        x0, y0 = int(r.x0 * w), int(r.y0 * h)
        x1, y1 = max(int(r.x1 * w), x0 + 1), max(int(r.y1 * h), y0 + 1)
        inside = _darkness(rows, x0, y0, x1, y1)
        blank = _darkness(rows, w - (x1 - x0) - 2, h - (y1 - y0) - 2, w - 2, h - 2)
        assert blank < 1
        assert inside > 20 * max(blank, 1)


def test_word_region_is_right_of_previous_word():
    p, (g,) = _geoms(build_positioned_pdf([LINES]))
    t = _block_text(p, 0)
    a = regions_for(g, t, *_span(t, "alpha"))
    b = regions_for(g, t, *_span(t, "beta"))
    assert a.precision == b.precision == Precision.EXACT_REGION
    assert b.regions[0].x0 >= a.regions[0].x1


def test_two_line_span_gives_two_regions():
    p, (g,) = _geoms(build_positioned_pdf([LINES]))
    t = _block_text(p, 0)
    res = regions_for(g, t, t.index("gamma"), t.index("delta") + 5)
    assert len(res.regions) == 2
    assert res.regions[1].y0 > res.regions[0].y0


def test_ink_rotate_0():
    _ink_check(build_positioned_pdf([LINES]), "beta")


def test_ink_rotate_90():
    _ink_check(build_positioned_pdf([LINES], rotate=90), "beta")


def test_ink_offset_cropbox():
    _ink_check(build_positioned_pdf([LINES], cropbox=(50, 600, 400, 760)), "beta")


def test_right_column_word_is_right_of_centre():
    p, (g,) = _geoms(build_positioned_pdf([[(72, 700, "left"), (400, 700, "right")]]))
    t = _block_text(p, 0)
    res = regions_for(g, t, *_span(t, "right"))
    assert res.regions[0].x0 > 0.5


def test_second_page_offsets_use_no_separator():
    p, geoms = _geoms(build_positioned_pdf([[(72, 700, "first page")], [(72, 700, "second page")]]))
    assert len(geoms) == 2
    for i, start in enumerate(p.page_starts):
        assert p.source_map.to_original(start, start).start == sum(len(_block_text(p, k)) for k in range(i))
    t = _block_text(p, 1)
    res = regions_for(geoms[1], t, *_span(t, "second"))
    assert res.precision == Precision.EXACT_REGION and res.regions[0].page_index == 1


def test_changed_extractor_version_raises():
    pdf = build_positioned_pdf([LINES])
    with pytest.raises(ExtractionError) as err:
        build_page_geometry(pdf, replace(_payload(pdf), extractor_version="0+other"), max_pages=10)
    assert err.value.code == "geometry_view_mismatch"


def test_changed_canonical_text_raises():
    pdf = build_positioned_pdf([LINES])
    other = _payload(build_positioned_pdf([[(72, 700, "alpha beta gammA"), (72, 680, "delta epsilon")]]))
    with pytest.raises(ExtractionError) as err:
        build_page_geometry(pdf, replace(_payload(pdf), canonical_text=other.canonical_text), max_pages=10)
    assert err.value.code == "geometry_view_mismatch"
    assert "alpha" not in str(err.value)


def test_whitespace_only_range_is_page_only():
    p, (g,) = _geoms(build_positioned_pdf([LINES]))
    t = _block_text(p, 0)
    i = t.index(" ")
    res = regions_for(g, t, i, i + 1)
    assert res.precision == Precision.PAGE_ONLY and res.regions == ()


def test_json_round_trip_and_strict_rejects():
    p, (g,) = _geoms(build_positioned_pdf([LINES]))
    n = len(_block_text(p, 0))
    raw = json.loads(json.dumps(g.to_json()))
    assert PageGeometry.from_json(raw, block_length=n) == g

    def bad(**kw):
        d = json.loads(json.dumps(raw))
        d.update(kw)
        with pytest.raises(ExtractionError):
            PageGeometry.from_json(d, block_length=n)

    bad(boxes=raw["boxes"][:-4])
    bad(boxes=[float(v) for v in raw["boxes"]])
    bad(boxes=[True] + raw["boxes"][1:])
    bad(boxes=[UNIT + 1] + raw["boxes"][1:])
    bad(width_pt=float("nan"))
    bad(rotation=45)
    bad(scheme="other")
    bad(extra=1)
    with pytest.raises(ExtractionError):
        PageGeometry.from_json({k: v for k, v in raw.items() if k != "unit"}, block_length=n)


def test_regions_never_empty_for_exact_or_approximate():
    p, (g,) = _geoms(build_positioned_pdf([LINES]))
    t = _block_text(p, 0)
    for s in range(0, len(t), 3):
        for e in range(s, min(len(t), s + 9) + 1):
            res = regions_for(g, t, s, e)
            if res.precision in (Precision.EXACT_REGION, Precision.APPROXIMATE_REGION):
                assert res.regions
            else:
                assert res.regions == () and res.reason == "no_char_boxes"


def _geom(boxes: list[tuple[int, int, int, int]]) -> PageGeometry:
    flat = tuple(v for b in boxes for v in b)
    return PageGeometry(0, "b00000", 0, (0.0, 0.0, 612.0, 792.0), 612.0, 792.0, flat)


def test_unselected_character_inside_union_is_approximate():
    # "a" is wide and "b" sits inside its rectangle: b's centre is inside the union of the selected range
    g = _geom([(0, 0, 50, 10), (20, 0, 30, 10), (60, 0, 70, 10)])
    res = regions_for(g, "abc", 0, 1)
    assert res.precision == Precision.APPROXIMATE_REGION and res.reason == "overlaps_unselected"
    assert len(res.regions) == 1
    res = regions_for(g, "abc", 2, 3)
    assert res.precision == Precision.EXACT_REGION and res.reason is None


def test_partial_boxes_and_inexact_mapping_are_approximate():
    g = _geom([(0, 0, 10, 10), NO_BOX, (20, 0, 30, 10)])
    res = regions_for(g, "abc", 0, 3)
    assert res.precision == Precision.APPROXIMATE_REGION and res.reason == "partial_boxes"
    g = _geom([(0, 0, 10, 10), (12, 0, 20, 10)])
    res = regions_for(g, "ab", 0, 2, mapping_exact=False)
    assert res.precision == Precision.APPROXIMATE_REGION and res.reason == "inexact_mapping"


def test_page_regions_does_not_import_pypdfium2():
    code = (
        "import sys; import rag_foundry_ingestion.page_regions; "
        "sys.exit(1 if any(m == 'pypdfium2' or m.startswith('pypdfium2.') for m in sys.modules) else 0)"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_render_single_page_errors():
    pdf = build_positioned_pdf([LINES])
    with pytest.raises(ExtractionError) as err:
        render_pdf_page(pdf, 5)
    assert err.value.code == "page_image_invalid"
    with pytest.raises(ExtractionError) as err:
        render_pdf_page(pdf, 0, max_pixels=10)
    assert err.value.code == "page_render_limit"
