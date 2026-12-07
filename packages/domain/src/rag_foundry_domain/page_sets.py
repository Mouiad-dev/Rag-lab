"""PDF page sets (ADR-0031): one immutable manifest per extraction view and geometry scheme."""

from datetime import UTC, datetime
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field

from rag_foundry_domain.documents import Scope, Sha256Hex, UtcDatetime, Uuid4, new_id

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class NewPageSet(BaseModel):
    model_config = _FROZEN
    extraction_view_id: Uuid4
    geometry_scheme: Annotated[str, Field(min_length=1, max_length=64)]
    pdfium_version: Annotated[str, Field(min_length=1, max_length=64)]  # str(pypdfium2.version.PDFIUM_INFO)
    page_count: Annotated[int, Field(ge=1)]
    manifest_key: Annotated[str, Field(min_length=1, max_length=512)]
    manifest_sha256: Sha256Hex


class PageSet(NewPageSet):
    id: Uuid4
    tenant_id: Uuid4
    project_id: Uuid4
    created_at: UtcDatetime


class PageSetRepository(Protocol):
    async def create_or_get(self, scope: Scope, new: NewPageSet) -> PageSet:
        """Return the page set for (view, scheme) in scope, creating it if absent. Unknown view: NotFoundError."""
        ...

    async def find(self, scope: Scope, view_id: str, scheme: str) -> PageSet | None: ...


class InMemoryPageSetRepository:
    def __init__(self, extractions=None) -> None:
        self._extractions = extractions
        self._rows: dict[tuple[str, str, str, str], PageSet] = {}

    async def create_or_get(self, scope: Scope, new: NewPageSet) -> PageSet:
        key = (scope.tenant_id, scope.project_id, new.extraction_view_id, new.geometry_scheme)
        found = self._rows.get(key)
        if found is not None:
            return found
        if self._extractions is not None:
            await self._extractions.get_view(scope, new.extraction_view_id)  # raises NotFoundError
        row = PageSet(
            **new.model_dump(),
            id=new_id(),
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            created_at=datetime.now(UTC),
        )
        self._rows[key] = row
        return row

    async def find(self, scope: Scope, view_id: str, scheme: str) -> PageSet | None:
        return self._rows.get((scope.tenant_id, scope.project_id, view_id, scheme))
