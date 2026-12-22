"""One read-only view of the file side of the pipeline: files, reading, indexing and their jobs.

Every number is read from storage. Unknown values are null, never 0. No file names, text or paths.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict
from rag_foundry_domain import Scope
from rag_foundry_domain.pipeline_status import BuildingIndex
from rag_foundry_jobs.extraction import EXTRACTION_JOB_TYPE
from rag_foundry_jobs.index_build import INDEX_BUILD_JOB_TYPE, INDEX_BUILD_TIMEOUT_S
from rag_foundry_jobs.models import JobStatus
from rag_foundry_jobs.ports import JobError, JobQueue

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import ClockDep, JobsDep, SettingsDep, UowDep
from rag_foundry_api.errors import api_error

_JOB_TYPES = (EXTRACTION_JOB_TYPE, INDEX_BUILD_JOB_TYPE)
_JOB_WINDOW = timedelta(minutes=15)
_JOB_LIMIT = 20
# The index job stops after this time. `rag-foundry-index build` has no job and no time limit, so a longer
# command-line build leaves the status while it still runs. That is the price of not showing dead builds for ever.
_BUILD_WINDOW = timedelta(seconds=INDEX_BUILD_TIMEOUT_S)


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PipelineFilesView(_View):
    count: int
    versions: int
    last_added_at: datetime | None


class PipelineReadingView(_View):
    files_read: int
    files_waiting: int
    pages: int | None
    chars: int
    blocks: int


class PipelineReadyIndexView(_View):
    id: str
    chunk_count: int
    files: int
    embedding_model: str
    embedding_dim: int
    chunker_id: str
    ready_at: datetime | None
    build_ms: int | None


class PipelineBuildingIndexView(_View):
    id: str
    chunks_saved: int
    chunks_planned: int | None
    files: int
    started_at: datetime


class PipelineIndexView(_View):
    ready: PipelineReadyIndexView | None
    building: PipelineBuildingIndexView | None
    files_not_indexed: int


class PipelineJobView(_View):
    job_id: str
    job_type: str
    status: JobStatus
    attempt: int
    error_code: str | None
    created_at: datetime
    updated_at: datetime


class PipelineStatusView(_View):
    contract_version: Literal["1.0"]
    at: datetime
    files: PipelineFilesView
    reading: PipelineReadingView
    index: PipelineIndexView
    jobs: list[PipelineJobView] | None  # null when this server has no readable job records


_ACTIVE = frozenset({JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.RETRY_WAIT})


async def _is_abandoned(jobs: JobQueue, scope: Scope, building: BuildingIndex) -> bool:
    """True when the job behind this build has ended (a killed worker leaves its version in `building`).

    A job queued after the build started cannot own it. With no job at all it is a command-line build: keep it.
    """
    items = await jobs.list_recent(
        scope, job_types=(INDEX_BUILD_JOB_TYPE,), ended_since=building.started_at, limit=_JOB_LIMIT
    )
    records = [i.record for i in items]
    if any(r.status in _ACTIVE and r.created_at <= building.started_at for r in records):
        return False
    return any(r.status not in _ACTIVE for r in records)


async def get_pipeline_status(
    project_id: str, auth: Auth, uow: UowDep, jobs: JobsDep, settings: SettingsDep, clock: ClockDep
) -> PipelineStatusView:
    scope: Scope = auth.scope_for(project_id)
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    now = clock()
    # Jobs are read first: a job shown as succeeded then always has its result in the numbers below.
    recent: list[PipelineJobView] | None = None
    if settings.job_engine != "postgres":
        jobs = None
    if jobs is not None:
        try:
            items = await jobs.list_recent(scope, job_types=_JOB_TYPES, ended_since=now - _JOB_WINDOW, limit=_JOB_LIMIT)
        except JobError:
            raise api_error(503, "storage_unavailable", "job store is unavailable") from None
        recent = [
            PipelineJobView(
                job_id=i.record.job_id,
                job_type=i.job_type,
                status=i.record.status,
                attempt=i.record.attempt,
                error_code=i.record.last_error_code,
                created_at=i.record.created_at,
                updated_at=i.record.updated_at,
            )
            for i in items
        ]
        # The store returns active jobs first so that they never fall off the list; the view is newest first.
        recent.sort(key=lambda j: (j.created_at, j.job_id), reverse=True)
    async with uow(read_only=True) as unit:
        corpus = await unit.extractions.corpus_stats(scope)
        index = await unit.indexes.index_status(scope, building_since=now - _BUILD_WINDOW)
    ready, building = index.ready, index.building
    if jobs is not None and building is not None:
        try:
            abandoned = await _is_abandoned(jobs, scope, building)
        except JobError:
            raise api_error(503, "storage_unavailable", "job store is unavailable") from None
        if abandoned:
            # The build may have finished between the two reads: read again, so its result is not missing.
            async with uow(read_only=True) as unit:
                index = await unit.indexes.index_status(scope, building_since=now - _BUILD_WINDOW)
            ready = index.ready
            stale_id, building = building.id, index.building
            if building is not None and building.id == stale_id:
                building = None
    return PipelineStatusView(
        contract_version="1.0",
        at=now,
        files=PipelineFilesView(count=corpus.files, versions=corpus.versions, last_added_at=corpus.last_added_at),
        reading=PipelineReadingView(
            files_read=corpus.files_read,
            files_waiting=corpus.files_waiting,
            pages=corpus.pages,
            chars=corpus.chars,
            blocks=corpus.blocks,
        ),
        index=PipelineIndexView(
            ready=None
            if ready is None
            else PipelineReadyIndexView(
                id=ready.id,
                chunk_count=ready.chunk_count,
                files=ready.files,
                embedding_model=ready.embedding_model,
                embedding_dim=ready.embedding_dim,
                chunker_id=ready.chunker_id,
                ready_at=ready.ready_at,
                build_ms=ready.build_ms,
            ),
            building=None
            if building is None
            else PipelineBuildingIndexView(
                id=building.id,
                chunks_saved=building.chunks_saved,
                chunks_planned=building.chunks_planned,
                files=building.files,
                started_at=building.started_at,
            ),
            files_not_indexed=index.files_not_indexed,
        ),
        jobs=recent,
    )


def register_pipeline_status_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/pipeline-status",
        get_pipeline_status,
        methods=["GET"],
        response_model=PipelineStatusView,
    )
