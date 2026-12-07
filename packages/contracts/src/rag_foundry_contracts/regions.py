"""``anchors:regions`` request/response contract models, version 1.0 (ADR-0031 D7).

Additive and framework-neutral: no server, ORM or HTTP imports. ``SourceAnchor`` and the resolve contracts are
reused unchanged. Regions are never invented: a precision other than ``exact_region`` or ``approximate_region``
carries no regions.
"""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from rag_foundry_contracts.resolve import (
    MAX_ANCHOR_ID_LENGTH,
    MAX_RESOLVE_ANCHORS,
    AnchorIdStr,
    ResolutionStatus,
)
from rag_foundry_contracts.source import PageRegion, Precision, SourceAnchor, _Model, check_contract_version

REGIONS_CONTRACT_VERSION = "1.0"


class RegionReason(StrEnum):
    """Why a result is not an ``exact_region``: a resolve reason or a region reason."""

    FOREIGN_NAMESPACE = "foreign_namespace"
    NOT_FOUND = "not_found"
    SOURCE_MISMATCH = "source_mismatch"
    UNSUPPORTED_PRECISION = "unsupported_precision"
    BLOCK_NOT_FOUND = "block_not_found"
    RANGE_OUT_OF_BOUNDS = "range_out_of_bounds"
    QUOTE_MISMATCH = "quote_mismatch"
    PREFIX_MISMATCH = "prefix_mismatch"
    SUFFIX_MISMATCH = "suffix_mismatch"
    PAGE_MISMATCH = "page_mismatch"
    INTEGRITY_ERROR = "integrity_error"
    NOT_PDF = "not_pdf"
    NO_PAGE_SET = "no_page_set"
    NO_GEOMETRY = "no_geometry"
    NO_CHAR_BOXES = "no_char_boxes"
    INEXACT_MAPPING = "inexact_mapping"
    PARTIAL_BOXES = "partial_boxes"
    OVERLAPS_UNSELECTED = "overlaps_unselected"


class PageView(_Model):
    """Geometry of the stored upright page view the regions refer to (PDF points)."""

    rotation: Literal[0, 90, 180, 270]
    bbox_pt: Annotated[tuple[float, float, float, float], Field(description="x0, y0, x1, y1 in PDF points")]
    width_pt: float = Field(gt=0)
    height_pt: float = Field(gt=0)
    geometry_scheme: str = Field(min_length=1, max_length=64)


class AnchorRegionResult(_Model):
    anchor_id: AnchorIdStr
    resolution_status: ResolutionStatus
    reason: RegionReason | None = None
    precision: Precision
    page_index: int | None = Field(default=None, ge=0)
    regions: tuple[PageRegion, ...] = ()
    page_view: PageView | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        has_regions = self.precision in (Precision.EXACT_REGION, Precision.APPROXIMATE_REGION)
        if self.precision is Precision.EXACT_TEXT:
            raise ValueError("exact_text is not a region precision")
        if has_regions:
            if not self.regions or self.page_index is None or self.page_view is None:
                raise ValueError("a region precision requires regions, page_index and page_view")
            if any(r.page_index != self.page_index for r in self.regions):
                raise ValueError("every region page_index must equal page_index")
            if self.resolution_status is not ResolutionStatus.EXACT:
                raise ValueError("regions require an exact resolution")
        else:
            if self.regions or self.page_view is not None:
                raise ValueError("regions and page_view are allowed only for a region precision")
        if self.precision is Precision.EXACT_REGION:
            if self.reason is not None:
                raise ValueError("exact_region has no reason")
        elif self.reason is None:
            raise ValueError("a reason is required unless the precision is exact_region")
        if self.precision is Precision.UNAVAILABLE and self.page_index is not None:
            raise ValueError("unavailable has no page_index")
        if self.precision is Precision.PAGE_ONLY and self.page_index is None:
            raise ValueError("page_only requires page_index")
        return self


class AnchorRegionsRequest(_Model):
    contract_version: str = REGIONS_CONTRACT_VERSION
    anchors: tuple[SourceAnchor, ...] = Field(min_length=1, max_length=MAX_RESOLVE_ANCHORS)

    @field_validator("contract_version")
    @classmethod
    def _check_version(cls, v: str) -> str:
        return check_contract_version(v)

    @model_validator(mode="after")
    def _anchor_ids_fit_results(self) -> Self:
        if any(len(a.anchor_id) > MAX_ANCHOR_ID_LENGTH for a in self.anchors):
            raise ValueError(f"anchor_id must be at most {MAX_ANCHOR_ID_LENGTH} characters")
        return self


class AnchorRegionsResponse(_Model):
    """Results in the same order as the request anchors."""

    contract_version: str = REGIONS_CONTRACT_VERSION
    results: tuple[AnchorRegionResult, ...]

    @field_validator("contract_version")
    @classmethod
    def _check_version(cls, v: str) -> str:
        return check_contract_version(v)
