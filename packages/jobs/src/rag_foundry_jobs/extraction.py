"""Shared contract for durable document version extraction jobs."""

from pydantic import BaseModel, ConfigDict, Field, StrictStr

EXTRACTION_JOB_TYPE = "extraction.run"


class ExtractionJobPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    document_id: StrictStr = Field(min_length=1, max_length=200)
    version_id: StrictStr = Field(min_length=1, max_length=200)


def extraction_idempotency_key(document_id: str, version_id: str) -> str:
    return f"extract:{document_id}:{version_id}"
