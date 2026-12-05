"""SQL implementation of the experiment run repository (P9.5)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.experiments import (
    ExperimentRun,
    ExperimentRunSummary,
    NewExperimentRun,
    parse_experiment_id,
    validate_list_args,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write

_SUMMARY_COLUMNS = """id, tenant_id, project_id, run_id, dataset_id, dataset_version, code_version,
    techniques_json, splits_json, results_sha256, recorded_by, recorded_at"""
_SCOPE = "tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid)"


def _uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _fields(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "scope": Scope(tenant_id=str(row["tenant_id"]), project_id=str(row["project_id"])),
        "run_id": row["run_id"],
        "dataset_id": row["dataset_id"],
        "dataset_version": row["dataset_version"],
        "code_version": row["code_version"],
        "techniques": json.loads(row["techniques_json"]),
        "splits": json.loads(row["splits_json"]),
        "results_sha256": row["results_sha256"],
        "recorded_by": row["recorded_by"],
        "recorded_at": row["recorded_at"],
    }


class SqlExperimentRunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _ids(scope: Scope) -> tuple[str, str]:
        tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
        if tenant is None or project is None:
            raise NotFoundError()
        return tenant, project

    async def record(self, scope: Scope, new: NewExperimentRun, now: datetime) -> ExperimentRun:
        tenant, project = self._ids(scope)
        if now.utcoffset() is None:
            raise ValueError("recorded_at must be timezone-aware")
        key = {"t": tenant, "p": project, "sha": new.results_sha256}
        async with write(self._session) as session:
            await session.execute(
                text("""INSERT INTO experiment_runs
                    (id, tenant_id, project_id, run_id, dataset_id, dataset_version, code_version,
                     techniques_json, splits_json, results_json, results_sha256, recorded_by, recorded_at)
                    VALUES (CAST(:id AS uuid), CAST(:t AS uuid), CAST(:p AS uuid), :run_id, :dataset_id,
                     :dataset_version, :code_version, :techniques, :splits, :results, :sha, :by, :now)
                    ON CONFLICT (tenant_id, project_id, results_sha256) DO NOTHING"""),
                {
                    **key,
                    "id": str(uuid.uuid4()),
                    "run_id": new.run_id,
                    "dataset_id": new.dataset_id,
                    "dataset_version": new.dataset_version,
                    "code_version": new.code_version,
                    "techniques": json.dumps([t.model_dump() for t in new.techniques], separators=(",", ":")),
                    "splits": json.dumps(list(new.splits), separators=(",", ":")),
                    "results": new.results_json,
                    "by": new.recorded_by,
                    "now": now,
                },
            )
            row = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_SUMMARY_COLUMNS}, results_json FROM experiment_runs "
                            f"WHERE {_SCOPE} AND results_sha256 = :sha"
                        ),
                        key,
                    )
                )
                .mappings()
                .one()
            )
        return ExperimentRun(**_fields(row), results_json=row["results_json"])

    async def list_runs(
        self, scope: Scope, *, limit: int = 50, before: tuple[datetime, str] | None = None
    ) -> tuple[ExperimentRunSummary, ...]:
        validate_list_args(limit, before)
        try:
            tenant, project = self._ids(scope)
        except NotFoundError:
            return ()
        params: dict[str, Any] = {"t": tenant, "p": project, "limit": limit}
        cursor = ""
        if before is not None:
            cursor = " AND (recorded_at, id) < (:before_at, CAST(:before_id AS uuid))"
            params |= {"before_at": before[0], "before_id": before[1]}
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_SUMMARY_COLUMNS} FROM experiment_runs WHERE {_SCOPE}{cursor} "
                            "ORDER BY recorded_at DESC, id DESC LIMIT :limit"
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
        return tuple(ExperimentRunSummary(**_fields(row)) for row in rows)

    async def get(self, scope: Scope, id: str) -> ExperimentRun:
        tenant, project = self._ids(scope)
        canonical = parse_experiment_id(id)
        if canonical is None:
            raise NotFoundError()
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_SUMMARY_COLUMNS}, results_json FROM experiment_runs "
                            f"WHERE {_SCOPE} AND id = CAST(:id AS uuid)"
                        ),
                        {"t": tenant, "p": project, "id": canonical},
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise NotFoundError()
        return ExperimentRun(**_fields(row), results_json=row["results_json"])
