"""Shared contract for the durable index rebuild job (ADR-0037 D11)."""

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator

INDEX_BUILD_JOB_TYPE = "index.build"


class IndexBuildJobPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_index_version_id: StrictStr = Field(min_length=1, max_length=200)
    chunk_size: StrictInt = Field(ge=32, le=8000)
    chunk_overlap: StrictInt = Field(ge=0)

    @model_validator(mode="after")
    def _overlap_within_quarter(self) -> "IndexBuildJobPayload":
        if self.chunk_overlap > self.chunk_size // 4:
            raise ValueError("chunk_overlap must be at most chunk_size // 4")
        return self


def index_build_idempotency_key(source_id: str, size: int, overlap: int) -> str:
    return f"index:{source_id}:c05:{size}:{overlap}"
