import asyncio
import hashlib

import pytest
from rag_foundry_domain.errors import PipelineError
from rag_foundry_domain.pipeline_testing import (
    PIPELINE_REPOSITORY_CHECKS,
    InMemoryPipelineRepository,
    make_new_pipeline,
)
from rag_foundry_domain.pipelines import NewSavedPipeline


async def _factory():
    return InMemoryPipelineRepository()


@pytest.mark.parametrize("check", PIPELINE_REPOSITORY_CHECKS, ids=lambda check: check.__name__)
def test_in_memory_pipeline_repository_checks(check):
    asyncio.run(check(_factory))


def _new(**overrides):
    spec = overrides.pop("spec_json", "{}")
    values = {
        "name": "n",
        "description": "",
        "spec_json": spec,
        "spec_schema_version": 1,
        "spec_sha256": hashlib.sha256(spec.encode("utf-8")).hexdigest(),
    }
    values.update(overrides)
    return NewSavedPipeline(**values)


def test_new_pipeline_validation():
    assert _new(name="café").name == "café"
    assert _new(name="x" * 100)
    for bad in ("", "   ", "x" * 101):
        with pytest.raises(ValueError):
            _new(name=bad)
    with pytest.raises(ValueError):
        _new(description="d" * 501)
    assert _new(description="d" * 500)
    with pytest.raises(ValueError):
        _new(spec_sha256="0" * 64)
    big = '"' + "a" * 16_383 + '"'
    with pytest.raises(ValueError):
        _new(spec_json=big)
    assert _new(spec_json='"' + "a" * 16_382 + '"')
    multibyte = '"' + "é" * 8_192 + '"'  # 16,386 bytes, 8,194 chars
    with pytest.raises(ValueError):
        _new(spec_json=multibyte)


def test_pipeline_error_codes():
    assert PipelineError("name_taken").code == "name_taken"
    with pytest.raises(ValueError):
        PipelineError("other")


def test_make_new_pipeline_is_valid():
    assert make_new_pipeline("x").name == "x"


def test_control_characters_rejected():
    for bad in ("a\x00b", "a\nb", "a\tb", "a\x1fb"):
        with pytest.raises(ValueError):
            _new(name=bad)
    for bad in ("a\x00b", "a\x1bb"):
        with pytest.raises(ValueError):
            _new(description=bad)
    assert _new(description="line1\n\tline2")
