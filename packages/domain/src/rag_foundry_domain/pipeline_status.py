"""Read-only numbers for the file side of the pipeline: files, reading and indexing. No names, text or paths."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from rag_foundry_domain.documents import UtcDatetime, Uuid4

_FROZEN = ConfigDict(frozen=True, extra="forbid")
_Count = Annotated[int, Field(ge=0)]


class CorpusStats(BaseModel):
    """Totals of one project. Reading totals cover the newest view of each document's latest version."""

    model_config = _FROZEN
    files: _Count
    versions: _Count
    last_added_at: UtcDatetime | None  # created_at of the newest document version
    files_read: _Count
    files_waiting: _Count  # the latest version has no view yet
    pages: _Count | None  # None when no read file has pages
    chars: _Count
    blocks: _Count


class ReadyIndex(BaseModel):
    model_config = _FROZEN
    id: Uuid4
    chunk_count: _Count
    files: _Count
    embedding_model: str
    embedding_dim: int
    chunker_id: str
    created_at: UtcDatetime
    ready_at: UtcDatetime | None

    @property
    def build_ms(self) -> int | None:
        """Time to embed and save the chunks. None when unknown or when the clocks disagree."""
        if self.ready_at is None or self.ready_at < self.created_at:
            return None
        return int((self.ready_at - self.created_at).total_seconds() * 1000)


class BuildingIndex(BaseModel):
    model_config = _FROZEN
    id: Uuid4
    chunks_saved: _Count  # highest saved ordinal + 1; exact because builds save ordinals in order from 0
    chunks_planned: _Count | None  # None for versions created before migration 0028
    files: _Count
    started_at: UtcDatetime


class IndexStatus(BaseModel):
    model_config = _FROZEN
    ready: ReadyIndex | None
    building: BuildingIndex | None
    files_not_indexed: _Count


def visible_building(ready: ReadyIndex | None, building: BuildingIndex | None) -> BuildingIndex | None:
    """Hide a build that a newer ready index has replaced (a killed worker leaves its version in `building`)."""
    if building is not None and ready is not None and building.started_at <= ready.created_at:
        return None
    return building
