import asyncio

import pytest
from pydantic import ValidationError
from rag_foundry_domain.errors import ExperimentError
from rag_foundry_domain.experiment_testing import (
    EXPERIMENT_REPOSITORY_CHECKS,
    InMemoryExperimentRunRepository,
    make_new_experiment_run,
)
from rag_foundry_domain.experiments import ExperimentTechnique, NewExperimentRun, results_sha256_of

_SHARED = InMemoryExperimentRunRepository()


async def _factory():
    return _SHARED  # one store, so the concurrent check sees a single repository


@pytest.mark.parametrize("check", EXPERIMENT_REPOSITORY_CHECKS, ids=lambda check: check.__name__)
def test_in_memory_experiment_repository_checks(check):
    asyncio.run(check(_factory))


def _values(**overrides):
    return {**dict(make_new_experiment_run()), **overrides}


def test_valid_run_hashes_utf8_bytes():
    new = NewExperimentRun(**_values(results_json='{"k":"é"}'))
    assert new.results_sha256 == results_sha256_of('{"k":"é"}')
    assert len(new.results_sha256) == 64


@pytest.mark.parametrize("run_id", ["run-ABCDEF0123456789", "run-0123", "x-0123456789abcdef", "run-0123456789abcdefa"])
def test_run_id_pattern(run_id):
    with pytest.raises(ValidationError):
        NewExperimentRun(**_values(run_id=run_id))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("dataset_id", ""),
        ("dataset_id", "x" * 129),
        ("dataset_version", "x" * 65),
        ("code_version", "x" * 81),
        ("recorded_by", ""),
        ("recorded_by", "x" * 129),
        ("results_json", ""),
    ],
)
def test_field_bounds(field, value):
    with pytest.raises(ValidationError):
        NewExperimentRun(**_values(**{field: value}))


def test_techniques_and_splits_bounds():
    tech = ExperimentTechnique(label="l", technique_id="T-1")
    assert NewExperimentRun(**_values(techniques=(tech,) * 20))
    for bad in ((), (tech,) * 21):
        with pytest.raises(ValidationError):
            NewExperimentRun(**_values(techniques=bad))
    assert NewExperimentRun(**_values(splits=("dev", "validation", "held_out")))
    for bad in ((), ("dev", "dev"), ("test",), ("dev", "validation", "held_out", "dev")):
        with pytest.raises(ValidationError):
            NewExperimentRun(**_values(splits=bad))


def test_extra_fields_rejected():
    with pytest.raises(ValidationError):
        NewExperimentRun(**_values(question_text="no"))


def test_results_too_large_is_coded_error():
    with pytest.raises(ExperimentError) as caught:
        NewExperimentRun(**_values(results_json="é" * 2_097_153))
    assert caught.value.code == "experiment_results_too_large"
    assert NewExperimentRun(**_values(results_json="é" * 2_097_152))


def test_experiment_error_codes():
    assert ExperimentError("experiment_results_too_large").code == "experiment_results_too_large"
    with pytest.raises(ValueError):
        ExperimentError("other")
