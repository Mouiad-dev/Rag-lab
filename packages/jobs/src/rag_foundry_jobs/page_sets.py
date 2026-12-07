"""Shared contract for durable PDF page set build jobs (ADR-0031)."""

from pydantic import BaseModel, ConfigDict, Field, StrictStr

PAGE_SET_JOB_TYPE = "pdf_pages.build"
PAGE_SET_GEOMETRY_SCHEME = "pdf-charbox-v1"


class PageSetJobPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    view_id: StrictStr = Field(min_length=1, max_length=200)


def page_set_idempotency_key(view_id: str) -> str:
    return f"pages:{view_id}:{PAGE_SET_GEOMETRY_SCHEME}"
