import pytest
from rag_foundry_api.container import validate_job
from rag_foundry_jobs.experiment_run import EXPERIMENT_RUN_JOB_TYPE
from rag_foundry_jobs.index_build import INDEX_BUILD_JOB_TYPE
from rag_foundry_jobs.ports import JobError


def test_index_build_is_accepted_and_unknown_type_is_not():
    validate_job(INDEX_BUILD_JOB_TYPE, {"source_index_version_id": "v1", "chunk_size": 400, "chunk_overlap": 100})
    with pytest.raises(JobError) as info:
        validate_job("index.unknown", {})
    assert info.value.code == "job_type_unknown"


def test_index_build_bad_payload_is_rejected():
    with pytest.raises(JobError) as info:
        validate_job(INDEX_BUILD_JOB_TYPE, {"source_index_version_id": "v1", "chunk_size": 400, "chunk_overlap": 101})
    assert info.value.code == "job_payload_invalid"


def test_experiment_run_is_accepted_and_unknown_type_is_not():
    validate_job(
        EXPERIMENT_RUN_JOB_TYPE,
        {
            "dataset_id": "set-a",
            "dataset_version": "1",
            "dataset_sha256": "a" * 64,
            "index_version_id": "v1",
            "technique_id": "R02",
            "technique_config": {},
            "requested_by": "admin-1",
        },
    )
    with pytest.raises(JobError) as info:
        validate_job("experiment.unknown", {})
    assert info.value.code == "job_type_unknown"
