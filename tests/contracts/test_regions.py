"""anchors:regions v1.0 contract tests."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from rag_foundry_contracts import (
    AnchorRegionResult,
    AnchorRegionsRequest,
    AnchorRegionsResponse,
    Precision,
    RegionReason,
    ResolutionReason,
)
from rag_foundry_contracts.export import render, schemas

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "packages" / "contracts" / "schemas"
FIXTURES = ROOT / "packages" / "contracts" / "fixtures" / "regions"

VIEW = {
    "rotation": 0,
    "bbox_pt": [0, 0, 612, 792],
    "width_pt": 612,
    "height_pt": 792,
    "geometry_scheme": "pdf-charbox-v1",
}


def _region(page=0):
    return {"page_index": page, "x0": 0.1, "y0": 0.1, "x1": 0.2, "y1": 0.2}


def _exact(**over):
    data = {
        "anchor_id": "a1",
        "resolution_status": "exact",
        "precision": "exact_region",
        "page_index": 0,
        "regions": [_region()],
        "page_view": VIEW,
    }
    data.update(over)
    return data


def _none(**over):
    data = {"anchor_id": "a1", "resolution_status": "mismatch", "reason": "quote_mismatch", "precision": "unavailable"}
    data.update(over)
    return data


def _load(name):
    return json.loads((FIXTURES / name).read_bytes().decode("utf-8"))


def test_fixtures_validate_and_correspond():
    request = AnchorRegionsRequest.model_validate(_load("request.json"))
    response = AnchorRegionsResponse.model_validate(_load("response.json"))
    assert [a.anchor_id for a in request.anchors] == [r.anchor_id for r in response.results]
    assert [r.precision for r in response.results] == [Precision.EXACT_REGION, Precision.UNAVAILABLE]


@pytest.mark.parametrize("name", ["anchor-regions-request.v1.json", "anchor-regions-response.v1.json"])
def test_committed_schema_matches_models(name):
    committed = (SCHEMA_DIR / name).read_bytes().decode("utf-8")
    assert committed == render(schemas()[name]), f"{name} drifted; run the export module"


def test_request_bounds_and_version():
    anchor = _load("request.json")["anchors"][0]
    AnchorRegionsRequest(anchors=[anchor])
    for count in (0, 101):
        with pytest.raises(ValidationError):
            AnchorRegionsRequest(anchors=[anchor] * count)
    with pytest.raises(ValidationError, match="unsupported contract major version 2"):
        AnchorRegionsRequest(contract_version="2.0", anchors=[anchor])
    with pytest.raises(ValidationError, match="unsupported contract major version 2"):
        AnchorRegionsResponse(contract_version="2.0", results=[])
    with pytest.raises(ValidationError):
        AnchorRegionsRequest(anchors=[anchor], tenant_id="t")


def test_valid_results():
    assert AnchorRegionResult(**_exact()).precision is Precision.EXACT_REGION
    AnchorRegionResult(**_exact(precision="approximate_region", reason="partial_boxes"))
    AnchorRegionResult(**_none(page_index=None))
    AnchorRegionResult(
        anchor_id="a1",
        resolution_status="exact",
        precision="page_only",
        reason="no_char_boxes",
        page_index=3,
    )


@pytest.mark.parametrize(
    "data",
    [
        _exact(regions=[]),  # region precision without regions
        _exact(page_index=None),
        _exact(page_view=None),
        _exact(regions=[_region(1)]),  # region page differs from page_index
        _exact(reason="partial_boxes"),  # exact_region with a reason
        _exact(precision="approximate_region"),  # approximate without a reason
        _exact(resolution_status="mismatch"),  # regions need an exact resolution
        _exact(precision="exact_text"),
        _none(regions=[_region()]),  # no regions for other precisions
        _none(page_view=VIEW),
        _none(reason=None),
        _none(page_index=0),
        {"anchor_id": "a1", "resolution_status": "exact", "precision": "page_only", "reason": "no_geometry"},
        _exact(extra_field=1),
    ],
)
def test_rejects_inconsistent_results(data):
    with pytest.raises(ValidationError):
        AnchorRegionResult(**data)


def test_every_resolution_reason_is_a_region_reason():
    assert {r.value for r in ResolutionReason} <= {r.value for r in RegionReason}
