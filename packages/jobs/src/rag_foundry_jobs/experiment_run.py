"""Shared contract for a durable frozen evaluation run."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr

EXPERIMENT_RUN_JOB_TYPE = "experiment.run"


class ExperimentRunJobPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    dataset_id: StrictStr = Field(min_length=1, max_length=64)
    dataset_version: StrictStr = Field(min_length=1, max_length=64)
    dataset_sha256: StrictStr = Field(pattern=r"^[0-9a-f]{64}$")
    index_version_id: StrictStr = Field(min_length=1, max_length=200)
    technique_id: Literal["R02", "R03", "R06"]
    technique_config: dict
    requested_by: StrictStr = Field(min_length=1, max_length=128)


def experiment_run_idempotency_key(dataset_sha256: str, index_version_id: str, technique_id: str) -> str:
    return f"experiment:{dataset_sha256}:{index_version_id}:{technique_id}"
