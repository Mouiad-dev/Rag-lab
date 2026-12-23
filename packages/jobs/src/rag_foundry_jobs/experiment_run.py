"""Shared contract for a durable frozen evaluation run."""

import hashlib
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr

EXPERIMENT_RUN_JOB_TYPE = "experiment.run"
# What a test measures. "a1" added the answer checks, so a test that only checked search can be run once more.
_TEST_VERSION = "a1"


class ExperimentRunJobPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    dataset_id: StrictStr = Field(min_length=1, max_length=64)
    dataset_version: StrictStr = Field(min_length=1, max_length=64)
    dataset_sha256: StrictStr = Field(pattern=r"^[0-9a-f]{64}$")
    index_version_id: StrictStr = Field(min_length=1, max_length=200)
    technique_id: Literal["R02", "R03", "R06"]
    technique_config: dict
    requested_by: StrictStr = Field(min_length=1, max_length=128)


def experiment_run_idempotency_key(
    dataset_sha256: str, index_version_id: str, technique_id: str, requested_by: str, sequence: int
) -> str:
    """Key for "run this test". `sequence` grows only when the earlier job failed or was cancelled.

    The job payload names who asked, and the store rejects a known key with another payload, so each person
    has their own key. The name is hashed to keep the key inside the store's 200 characters.
    """
    actor = hashlib.sha256(requested_by.encode("utf-8")).hexdigest()[:16]
    return f"experiment:{dataset_sha256}:{index_version_id}:{technique_id}:{actor}:{_TEST_VERSION}:{sequence}"
