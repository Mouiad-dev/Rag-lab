"""Read-only technique catalogue view. Shows the catalogue file as loaded; never writes or derives status."""

from __future__ import annotations

from collections import Counter

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import IndexingDep
from rag_foundry_api.errors import api_error


class CatalogueEntryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    category: str
    family: str
    phase: int
    roadmap_step: str
    legacy_milestone: str
    status: str
    catalog_status: str
    mechanism: str
    acceptance: str
    requirements_note: str
    primary_source: str | None
    date_added: str
    implementation_path: str | None
    evidence_path: str | None
    production_eligible: bool
    design_reference: str | None = None


class CatalogueView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int
    total: int
    counts_by_status: dict[str, int]
    counts_by_catalog_status: dict[str, int]
    allowed_plugin_kinds: dict[str, list[str]]
    entries: list[CatalogueEntryView]


async def list_catalogue_techniques(project_id: str, auth: Auth, indexing: IndexingDep) -> CatalogueView:
    auth.scope_for(project_id)
    if indexing is None:
        raise api_error(503, "technique_registry_unavailable", "technique registry is not available")
    catalogue = indexing.catalogue
    entries = [CatalogueEntryView.model_validate(e.model_dump()) for e in catalogue.entries]
    return CatalogueView(
        schema_version=catalogue.schema_version,
        total=len(entries),
        counts_by_status=dict(Counter(e.status for e in entries)),
        counts_by_catalog_status=dict(Counter(e.catalog_status for e in entries)),
        allowed_plugin_kinds={name: list(kinds) for name, kinds in catalogue.allowed_plugin_kinds},
        entries=entries,
    )


def register_catalogue_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/catalogue/techniques",
        list_catalogue_techniques,
        methods=["GET"],
        response_model=CatalogueView,
    )
