"""Scoped file overview for the Files page.

Each document loads its versions and latest version's views separately. This is N+1
service work per page, bounded by the page limit of 50.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import FastAPI, Query
from pydantic import BaseModel

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import ExtractionDep, IntakeDep
from rag_foundry_api.errors import api_error


class FileRowView(BaseModel):
    document_id: str
    name: str
    media_type: str
    latest_version_id: str
    version_count: int
    page_count: int | None
    status: Literal["ready", "not_read"]
    added_at: datetime
    updated_at: datetime


class FilesPageView(BaseModel):
    items: list[FileRowView]
    offset: int
    limit: int


def _available(service):
    if service is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return service


async def list_files(
    project_id: str,
    auth: Auth,
    intake: IntakeDep,
    extraction: ExtractionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=25, ge=1, le=50),
) -> FilesPageView:
    scope = auth.scope_for(project_id)
    intake = _available(intake)
    extraction = _available(extraction)
    documents = await intake.list_documents(scope, offset=offset, limit=limit)
    rows: list[FileRowView] = []
    for document in documents:
        versions = await intake.list_versions(scope, document.document_id)
        if not versions:
            continue
        latest = max(versions, key=lambda version: version.version_number)
        views = await extraction.list_views(scope, latest.id)
        # The port returns views sorted by (created_at, id); the last one is newest.
        newest_view = views[-1] if views else None
        rows.append(
            FileRowView(
                document_id=document.document_id,
                name=document.display_name,
                media_type=str(latest.media_type),
                latest_version_id=latest.id,
                version_count=len(versions),
                page_count=newest_view.page_count if newest_view else None,
                status="ready" if newest_view else "not_read",
                added_at=document.created_at,
                updated_at=latest.created_at,
            )
        )
    return FilesPageView(items=rows, offset=offset, limit=limit)


def register_files_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/files",
        list_files,
        methods=["GET"],
        response_model=FilesPageView,
    )
