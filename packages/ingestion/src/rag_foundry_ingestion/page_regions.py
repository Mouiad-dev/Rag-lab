"""Pure PDF page-region arithmetic (ADR-0031 D2, D5, D6). No PDFium import: the API may load this module.

`PageGeometry` holds one character box per code point of a page block's canonical text, as integers in
[0, UNIT] in the upright displayed page (top-left origin). `(-1, -1, -1, -1)` means "no box"; nothing is guessed.
`regions_for` turns a block-relative code-point range into line rectangles and an honest precision.
Errors and results never contain document text.
"""

import math
from dataclasses import dataclass
from typing import Any

from rag_foundry_contracts import PageRegion, Precision
from rag_foundry_domain.errors import ExtractionError

GEOMETRY_SCHEME = "pdf-charbox-v1"
UNIT = 100_000
NO_BOX = (-1, -1, -1, -1)
_FIELDS = frozenset(
    {"scheme", "unit", "page_index", "block_id", "rotation", "bbox_pt", "width_pt", "height_pt", "boxes"}
)
_LINE_OVERLAP = 0.5


def _bad() -> ExtractionError:
    return ExtractionError("integrity_mismatch", "page geometry is invalid")


def _is_int(v: Any) -> bool:
    return type(v) is int


def _finite_number(v: Any) -> bool:
    return type(v) in (int, float) and math.isfinite(v)


@dataclass(frozen=True)
class PageGeometry:
    page_index: int
    block_id: str
    rotation: int
    bbox_pt: tuple[float, float, float, float]
    width_pt: float
    height_pt: float
    boxes: tuple[int, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "scheme": GEOMETRY_SCHEME,
            "unit": UNIT,
            "page_index": self.page_index,
            "block_id": self.block_id,
            "rotation": self.rotation,
            "bbox_pt": list(self.bbox_pt),
            "width_pt": self.width_pt,
            "height_pt": self.height_pt,
            "boxes": list(self.boxes),
        }

    @classmethod
    def from_json(cls, raw: Any, *, block_length: int) -> "PageGeometry":
        """Strict decode. `block_length` is the code-point length of the block text the boxes belong to."""
        if not isinstance(raw, dict) or set(raw) != _FIELDS:
            raise _bad()
        if raw["scheme"] != GEOMETRY_SCHEME or not _is_int(raw["unit"]) or raw["unit"] != UNIT:
            raise _bad()
        if not _is_int(raw["page_index"]) or raw["page_index"] < 0:
            raise _bad()
        if not isinstance(raw["block_id"], str) or not raw["block_id"]:
            raise _bad()
        if not _is_int(raw["rotation"]) or raw["rotation"] not in (0, 90, 180, 270):
            raise _bad()
        bbox = raw["bbox_pt"]
        if not isinstance(bbox, list) or len(bbox) != 4 or not all(_finite_number(v) for v in bbox):
            raise _bad()
        if not (_finite_number(raw["width_pt"]) and _finite_number(raw["height_pt"])):
            raise _bad()
        if raw["width_pt"] <= 0 or raw["height_pt"] <= 0:
            raise _bad()
        boxes = raw["boxes"]
        if not isinstance(boxes, list) or len(boxes) != 4 * block_length:
            raise _bad()
        if not all(_is_int(v) for v in boxes):
            raise _bad()
        for i in range(0, len(boxes), 4):
            quad = tuple(boxes[i : i + 4])
            if quad == NO_BOX:
                continue
            x0, y0, x1, y1 = quad
            if not (0 <= x0 <= x1 <= UNIT and 0 <= y0 <= y1 <= UNIT):
                raise _bad()
        return cls(
            page_index=raw["page_index"],
            block_id=raw["block_id"],
            rotation=raw["rotation"],
            bbox_pt=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
            width_pt=float(raw["width_pt"]),
            height_pt=float(raw["height_pt"]),
            boxes=tuple(boxes),
        )


@dataclass(frozen=True)
class RegionResult:
    precision: Precision
    regions: tuple[PageRegion, ...] = ()
    reason: str | None = None


def _box(geom: PageGeometry, i: int) -> tuple[int, int, int, int] | None:
    q = geom.boxes[4 * i : 4 * i + 4]
    return None if q == NO_BOX else (q[0], q[1], q[2], q[3])


def _same_line(line: list[int], box: tuple[int, int, int, int]) -> bool:
    top, bottom = line[1], line[3]
    lo, hi = max(top, box[1]), min(bottom, box[3])
    smaller = min(bottom - top, box[3] - box[1])
    if smaller <= 0:
        # a zero-height box shares a line only when it lies within the line's vertical span
        return top <= box[1] <= bottom and top <= box[3] <= bottom
    return hi - lo >= _LINE_OVERLAP * smaller


def regions_for(
    geom: PageGeometry, block_text: str, start: int, end: int, *, mapping_exact: bool = True
) -> RegionResult:
    """Page regions for code points `[start, end)` of `block_text` (block-relative).

    `mapping_exact` is False when the caller knows the canonical-to-raw mapping of the range is not exact (ADR-0031
    D6 (a)); the result is then at best `approximate_region`.
    """
    if len(geom.boxes) != 4 * len(block_text):
        raise _bad()
    if not 0 <= start <= end <= len(block_text):
        raise ValueError("range out of bounds")
    selected = [i for i in range(start, end) if not block_text[i].isspace()]
    boxed = [(i, b) for i in selected if (b := _box(geom, i)) is not None]
    if not boxed:
        return RegionResult(Precision.PAGE_ONLY, (), "no_char_boxes")
    # lines: consecutive selected characters whose vertical extents overlap enough share one union rectangle
    lines: list[list[int]] = []
    for _, b in boxed:
        if lines and _same_line(lines[-1], b):
            ln = lines[-1]
            ln[0], ln[1], ln[2], ln[3] = min(ln[0], b[0]), min(ln[1], b[1]), max(ln[2], b[2]), max(ln[3], b[3])
        else:
            lines.append(list(b))
    regions = tuple(
        PageRegion(page_index=geom.page_index, x0=r[0] / UNIT, y0=r[1] / UNIT, x1=r[2] / UNIT, y1=r[3] / UNIT)
        for r in lines
    )
    reason: str | None = None
    if not mapping_exact:
        reason = "inexact_mapping"
    elif len(boxed) < len(selected):
        reason = "partial_boxes"
    else:
        for j in range(len(block_text)):
            if start <= j < end or block_text[j].isspace():
                continue
            b = _box(geom, j)
            if b is None:
                continue
            cx2, cy2 = b[0] + b[2], b[1] + b[3]  # twice the centre, to stay in integers
            if any(r[0] * 2 <= cx2 <= r[2] * 2 and r[1] * 2 <= cy2 <= r[3] * 2 for r in lines):
                reason = "overlaps_unselected"
                break
    precision = Precision.EXACT_REGION if reason is None else Precision.APPROXIMATE_REGION
    return RegionResult(precision, regions, reason)
