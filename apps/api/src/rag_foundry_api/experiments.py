"""Read-only stored experiment runs (summary list and detail with parsed results)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated

from fastapi import FastAPI, Query
from pydantic import BaseModel, ConfigDict, JsonValue
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.experiments import ExperimentRun, ExperimentRunSummary, parse_experiment_id

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import UowDep
from rag_foundry_api.errors import api_error

_NOT_FOUND = (404, "not_found", "not found")


class ExperimentTechniqueView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    technique_id: str


class ExperimentSummaryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    run_id: str
    dataset_id: str
    dataset_version: str
    code_version: str
    techniques: list[ExperimentTechniqueView]
    splits: list[str]
    recorded_by: str
    results_sha256: str
    recorded_at: datetime


class ExperimentListView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ExperimentSummaryView]
    next_before: datetime | None
    next_before_id: str | None


class ExperimentDetailView(ExperimentSummaryView):
    results: JsonValue


def _summary(row: ExperimentRunSummary) -> ExperimentSummaryView:
    return ExperimentSummaryView(
        id=row.id,
        run_id=row.run_id,
        dataset_id=row.dataset_id,
        dataset_version=row.dataset_version,
        code_version=row.code_version,
        techniques=[ExperimentTechniqueView(label=t.label, technique_id=t.technique_id) for t in row.techniques],
        splits=list(row.splits),
        recorded_by=row.recorded_by,
        results_sha256=row.results_sha256,
        recorded_at=row.recorded_at,
    )


def _detail(row: ExperimentRun) -> ExperimentDetailView:
    try:
        results = json.loads(row.results_json)
    except ValueError:
        raise api_error(500, "experiment_record_corrupt", "stored experiment record is corrupt") from None
    return ExperimentDetailView(**_summary(row).model_dump(), results=results)


def _require_uow(uow: UowDep):
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return uow


async def list_experiments(
    project_id: str,
    auth: Auth,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    before: datetime | None = None,
    before_id: str | None = None,
) -> ExperimentListView:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    cursor: tuple[datetime, str] | None = None
    if (before is None) != (before_id is None):
        raise api_error(422, "invalid_cursor", "before and before_id must be given together")
    if before is not None and before_id is not None:
        canonical_id = parse_experiment_id(before_id)
        if before.utcoffset() is None or canonical_id is None:
            raise api_error(422, "invalid_cursor", "invalid cursor")
        cursor = (before, canonical_id)
    async with factory(read_only=True) as unit:
        rows = await unit.experiments.list_runs(scope, limit=limit, before=cursor)
    items = [_summary(row) for row in rows]
    # A full page may be followed by an empty one; the cursor is the last item of the page.
    if len(rows) == limit:
        return ExperimentListView(items=items, next_before=rows[-1].recorded_at, next_before_id=rows[-1].id)
    return ExperimentListView(items=items, next_before=None, next_before_id=None)


async def get_experiment(project_id: str, experiment_id: str, auth: Auth, uow: UowDep) -> ExperimentDetailView:
    scope = auth.scope_for(project_id)
    factory = _require_uow(uow)
    eid = parse_experiment_id(experiment_id)
    if eid is None:
        raise api_error(*_NOT_FOUND)
    try:
        async with factory(read_only=True) as unit:
            row = await unit.experiments.get(scope, eid)
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    return _detail(row)


def register_experiment_routes(app: FastAPI) -> None:
    base = "/api/v1/projects/{project_id}/experiments"
    app.add_api_route(base, list_experiments, methods=["GET"], response_model=ExperimentListView)
    app.add_api_route(base + "/{experiment_id}", get_experiment, methods=["GET"], response_model=ExperimentDetailView)
