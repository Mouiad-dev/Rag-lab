"""PostgreSQL PageSetRepository. Every query is scoped by tenant and project.

create_or_get is race-safe: INSERT ... ON CONFLICT DO NOTHING on the unique key, then a scoped re-read.
The composite FK rejects a view outside the scope; that is mapped to NotFoundError.
"""

from datetime import UTC
from typing import Any

from rag_foundry_domain import NotFoundError, Scope, new_id
from rag_foundry_domain.page_sets import NewPageSet, PageSet
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write
from rag_foundry_storage.sql.repository import _canonical_uuid4

_COLUMNS = (
    "id, tenant_id, project_id, extraction_view_id, geometry_scheme, pdfium_version, page_count, "
    "manifest_key, manifest_sha256, created_at"
)
_FIND = text(
    f"SELECT {_COLUMNS} FROM pdf_page_sets WHERE tenant_id = :tenant_id AND project_id = :project_id "
    "AND extraction_view_id = :view_id AND geometry_scheme = :scheme"
)
_INSERT = text(
    "INSERT INTO pdf_page_sets (id, tenant_id, project_id, extraction_view_id, geometry_scheme, pdfium_version, "
    "page_count, manifest_key, manifest_sha256) VALUES (:id, :tenant_id, :project_id, :view_id, :scheme, "
    ":pdfium_version, :page_count, :manifest_key, :manifest_sha256) "
    "ON CONFLICT (tenant_id, project_id, extraction_view_id, geometry_scheme) DO NOTHING"
)


def _page_set(row: Any) -> PageSet:
    return PageSet(
        id=str(row.id),
        tenant_id=str(row.tenant_id),
        project_id=str(row.project_id),
        extraction_view_id=str(row.extraction_view_id),
        geometry_scheme=row.geometry_scheme,
        pdfium_version=row.pdfium_version,
        page_count=row.page_count,
        manifest_key=row.manifest_key,
        manifest_sha256=row.manifest_sha256,
        created_at=row.created_at.astimezone(UTC),
    )


class SqlPageSetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _params(scope: Scope, view_id: str, scheme: str) -> dict[str, str]:
        return {"tenant_id": scope.tenant_id, "project_id": scope.project_id, "view_id": view_id, "scheme": scheme}

    async def find(self, scope: Scope, view_id: str, scheme: str) -> PageSet | None:
        try:
            _canonical_uuid4(view_id)
        except NotFoundError:
            return None
        async with read(self._session) as session:
            row = (await session.execute(_FIND, self._params(scope, view_id, scheme))).one_or_none()
            return None if row is None else _page_set(row)

    async def create_or_get(self, scope: Scope, new: NewPageSet) -> PageSet:
        params = self._params(scope, new.extraction_view_id, new.geometry_scheme)
        async with write(self._session) as session:
            try:
                await session.execute(
                    _INSERT,
                    {
                        **params,
                        "id": new_id(),
                        "pdfium_version": new.pdfium_version,
                        "page_count": new.page_count,
                        "manifest_key": new.manifest_key,
                        "manifest_sha256": new.manifest_sha256,
                    },
                )
            except IntegrityError as exc:
                state = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
                if state != "23503":  # only foreign_key_violation means "view not in this scope"
                    raise
                raise NotFoundError() from None  # view not in this scope (composite FK)
            row = (await session.execute(_FIND, params)).one()
            return _page_set(row)
