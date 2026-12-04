"""Retrieval pipeline spec v1 contract tests."""

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from rag_foundry_contracts import RetrievalPipelineSpec, canonical_json, spec_sha256
from rag_foundry_contracts.export import render, schemas

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "packages" / "contracts" / "schemas"
FIXTURES = ROOT / "packages" / "contracts" / "fixtures" / "pipelines"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_bytes().decode("utf-8"))


@pytest.mark.parametrize("name", ["dense-dedup", "hybrid-rerank"])
def test_fixtures_validate(name):
    spec = RetrievalPipelineSpec.model_validate(_load(name))
    assert spec.retriever.technique_id.startswith("R")


def test_committed_schema_matches_models():
    name = "retrieval-pipeline.v1.json"
    committed = (SCHEMA_DIR / name).read_bytes().decode("utf-8")
    assert committed == render(schemas()[name]), f"{name} drifted; run the export module"


def test_rejects_unknown_top_level_field():
    with pytest.raises(ValidationError):
        RetrievalPipelineSpec.model_validate({**_load("dense-dedup"), "extra": 1})


def test_rejects_unknown_stage_field():
    data = _load("dense-dedup")
    data["retriever"]["extra"] = 1
    with pytest.raises(ValidationError):
        RetrievalPipelineSpec.model_validate(data)


def test_rejects_schema_version_2():
    with pytest.raises(ValidationError):
        RetrievalPipelineSpec.model_validate({**_load("dense-dedup"), "schema_version": 2})


def test_rejects_three_selectors():
    data = _load("dense-dedup")
    data["selectors"] = [{"technique_id": "R10"}] * 3
    with pytest.raises(ValidationError):
        RetrievalPipelineSpec.model_validate(data)


@pytest.mark.parametrize("bad", ["r02", "R2", "R002", "", "RR2"])
def test_rejects_bad_technique_id(bad):
    data = _load("dense-dedup")
    data["retriever"]["technique_id"] = bad
    with pytest.raises(ValidationError):
        RetrievalPipelineSpec.model_validate(data)


def test_rejects_bad_index_version_id():
    with pytest.raises(ValidationError):
        RetrievalPipelineSpec.model_validate({**_load("dense-dedup"), "index_version_id": "nope"})


def test_rejects_uppercase_index_version_id():
    data = _load("dense-dedup")
    with pytest.raises(ValidationError):
        RetrievalPipelineSpec.model_validate({**data, "index_version_id": data["index_version_id"].upper()})


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_rejects_non_finite_config_numbers(value):
    data = _load("dense-dedup")
    data["retriever"]["config"] = {"x": value}
    with pytest.raises(ValidationError):
        RetrievalPipelineSpec.model_validate(data)


def test_canonical_json_stable_under_key_reordering():
    data = _load("hybrid-rerank")
    reordered = dict(reversed(list(data.items())))
    reordered["retriever"] = dict(reversed(list(data["retriever"].items())))
    a = RetrievalPipelineSpec.model_validate(data)
    b = RetrievalPipelineSpec.model_validate(reordered)
    assert canonical_json(a) == canonical_json(b)
    assert spec_sha256(a) == spec_sha256(b)
    assert spec_sha256(a) == hashlib.sha256(canonical_json(a).encode("utf-8")).hexdigest()
    assert " " not in canonical_json(a)


def test_arabic_config_survives():
    data = _load("dense-dedup")
    data["retriever"]["config"] = {"note": "العربية"}
    spec = RetrievalPipelineSpec.model_validate(data)
    text = canonical_json(spec)
    assert "العربية" in text
    assert "\\u" not in text
    assert RetrievalPipelineSpec.model_validate_json(text) == spec


def _sized(pad: int) -> dict:
    data = _load("dense-dedup")
    data["retriever"]["config"] = {"pad": "x" * pad}
    return data


def test_rejects_over_16384_bytes_and_accepts_exact_limit():
    base = len(canonical_json(RetrievalPipelineSpec.model_validate(_sized(0))).encode("utf-8"))
    ok = RetrievalPipelineSpec.model_validate(_sized(16_384 - base))
    assert len(canonical_json(ok).encode("utf-8")) == 16_384
    with pytest.raises(ValidationError, match="pipeline_too_large"):
        RetrievalPipelineSpec.model_validate(_sized(16_384 - base + 1))
