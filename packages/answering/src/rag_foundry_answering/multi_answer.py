"""Result of an R35 multi-source answer: every piece of evidence keeps its source type, freshness and scope."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AnchorRef(_Frozen):
    """A pointer to corpus text: ids, span and a hash, never the passage's anchor text."""

    chunk_id: str
    extraction_view_id: str
    start: int
    end: int
    text_sha256: str


class SourceEvidence(_Frozen):
    """One cited-able item. `id` is the marker the answer cites: S (corpus), Q (SQL), T (tool) or W (web)."""

    id: str
    source_type: Literal["corpus", "sql", "tool", "web"]
    label: str
    tenant_id: str
    project_id: str
    fetched_at: datetime | None = None
    index_version: str | None = None
    anchors: tuple[AnchorRef, ...] = ()
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    row_count: int | None = None
    truncated: bool = False
    text: str | None = None
    url: str | None = None
    published_at: datetime | None = None
    origin: Literal["public_web"] | None = None  # R44 label: web text is public, never internal evidence
    untrusted: Literal[True] = True


class SourceFailure(_Frozen):
    source_id: str
    code: str
    approval_id: str | None = None  # opaque approval request id only, never arguments


class MultiSourceAnswer(_Frozen):
    status: Literal["answered", "abstained"]
    reason: str | None
    answer: str | None
    evidence: tuple[SourceEvidence, ...]
    sources_used: tuple[str, ...]
    sources_failed: tuple[SourceFailure, ...]
    warnings: tuple[str, ...]
    approvals: tuple[str, ...] = ()  # approval request ids that block the run (ids only)
