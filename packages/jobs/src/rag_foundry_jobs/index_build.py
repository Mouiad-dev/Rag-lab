"""Shared contract for the durable index build job (ADR-0037 D11)."""

import hashlib
from collections.abc import Iterable
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator

INDEX_BUILD_JOB_TYPE = "index.build"
INDEX_BUILD_TIMEOUT_S = 1800
MAX_INDEX_VIEWS = 100  # same limit as IndexService (ADR-0014 D3)

_Id = Annotated[StrictStr, Field(min_length=1, max_length=200)]


class IndexBuildJobPayload(BaseModel):
    """Exactly one input: an old index version (reuse its views) or the extraction views themselves."""

    model_config = ConfigDict(extra="forbid", strict=True)

    source_index_version_id: _Id | None = None
    extraction_view_ids: Annotated[list[_Id], Field(min_length=1, max_length=MAX_INDEX_VIEWS)] | None = None
    chunk_size: StrictInt = Field(ge=32, le=8000)
    chunk_overlap: StrictInt = Field(ge=0)

    @model_validator(mode="after")
    def _one_source(self) -> "IndexBuildJobPayload":
        if (self.source_index_version_id is None) == (self.extraction_view_ids is None):
            raise ValueError("set source_index_version_id or extraction_view_ids, not both")
        if self.extraction_view_ids is not None and len(set(self.extraction_view_ids)) != len(self.extraction_view_ids):
            raise ValueError("extraction_view_ids must be unique")
        return self

    @model_validator(mode="after")
    def _overlap_within_quarter(self) -> "IndexBuildJobPayload":
        if self.chunk_overlap > self.chunk_size // 4:
            raise ValueError("chunk_overlap must be at most chunk_size // 4")
        return self


def index_build_idempotency_key(source_id: str, size: int, overlap: int) -> str:
    return f"index:{source_id}:c05:{size}:{overlap}"


def index_views_idempotency_key(
    view_ids: Iterable[str], embedding_key: str, size: int, overlap: int, sequence: int
) -> str:
    """Key for "index these views". `sequence` grows only when an earlier job cannot answer the request."""
    digest = hashlib.sha256("\n".join((embedding_key, *sorted(view_ids))).encode("utf-8")).hexdigest()
    return f"index-views:{digest}:c05:{size}:{overlap}:{sequence}"
