"""SQL implementation of the saved pipeline repository (ADR-0028)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import NotFoundError, PipelineError
from rag_foundry_domain.pipelines import NewSavedPipeline, PipelineSummary, SavedPipeline, validate_page
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write

_JOIN = """FROM saved_pipelines p JOIN saved_pipeline_revisions r
    ON r.tenant_id = p.tenant_id AND r.project_id = p.project_id AND r.pipeline_id = p.id"""
_COLUMNS = """p.id, p.tenant_id, p.project_id, r.revision, r.name, r.description, r.spec_schema_version,
    r.spec_sha256, p.created_by, r.updated_by, p.created_at, r.created_at AS updated_at"""


def _uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _is_unique_violation(exc: IntegrityError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == "23505" or getattr(exc.orig, "pgcode", None) == "23505"


def _summary(row: Any) -> PipelineSummary:
    return PipelineSummary(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        revision=row["revision"],
        name=row["name"],
        description=row["description"],
        spec_schema_version=row["spec_schema_version"],
        spec_sha256=row["spec_sha256"],
        created_by=row["created_by"],
        updated_by=row["updated_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _full(row: Any) -> SavedPipeline:
    return SavedPipeline(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        revision=row["revision"],
        name=row["name"],
        description=row["description"],
        spec_json=row["spec_json"],
        spec_schema_version=row["spec_schema_version"],
        spec_sha256=row["spec_sha256"],
        created_by=row["created_by"],
        updated_by=row["updated_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class SqlPipelineRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _ids(scope: Scope, pipeline_id: str | None = None) -> tuple[str, str, str | None]:
        tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
        if tenant is None or project is None:
            raise NotFoundError()
        if pipeline_id is None:
            return tenant, project, None
        pid = _uuid(pipeline_id)
        if pid is None:
            raise NotFoundError()
        return tenant, project, pid

    @staticmethod
    async def _insert_revision(
        session: AsyncSession,
        key: dict[str, Any],
        revision: int,
        new: NewSavedPipeline,
        actor: str,
        now: datetime,
    ) -> None:
        await session.execute(
            text("""INSERT INTO saved_pipeline_revisions
                (tenant_id, project_id, pipeline_id, revision, name, description, spec_json,
                 spec_schema_version, spec_sha256, updated_by, created_at)
                VALUES (CAST(:t AS uuid), CAST(:p AS uuid), CAST(:id AS uuid), :revision, :name, :description,
                 :spec_json, :version, :sha, :actor, :now)"""),
            {
                **key,
                "revision": revision,
                "name": new.name,
                "description": new.description,
                "spec_json": new.spec_json,
                "version": new.spec_schema_version,
                "sha": new.spec_sha256,
                "actor": actor,
                "now": now,
            },
        )

    async def _fetch(self, session: AsyncSession, key: dict[str, Any], revision: int | None) -> SavedPipeline:
        row = (
            (
                await session.execute(
                    text(
                        f"SELECT {_COLUMNS}, r.spec_json {_JOIN} "
                        "WHERE p.tenant_id = CAST(:t AS uuid) AND p.project_id = CAST(:p AS uuid) "
                        "AND p.id = CAST(:id AS uuid) AND p.deleted_at IS NULL "
                        "AND r.revision = COALESCE(CAST(:revision AS integer), p.latest_revision)"
                    ),
                    {**key, "revision": revision},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise NotFoundError()
        return _full(row)

    async def create(self, scope: Scope, new: NewSavedPipeline, *, actor: str) -> SavedPipeline:
        tenant, project, _ = self._ids(scope)
        pipeline_id = str(uuid.uuid4())
        key = {"t": tenant, "p": project, "id": pipeline_id}
        now = datetime.now(UTC)
        try:
            async with write(self._session) as session:
                await session.execute(
                    text("""INSERT INTO saved_pipelines
                        (id, tenant_id, project_id, name, description, latest_revision, created_by,
                         created_at, updated_at)
                        VALUES (CAST(:id AS uuid), CAST(:t AS uuid), CAST(:p AS uuid), :name, :description, 1,
                         :actor, :now, :now)"""),
                    {**key, "name": new.name, "description": new.description, "actor": actor, "now": now},
                )
                await self._insert_revision(session, key, 1, new, actor, now)
                return await self._fetch(session, key, 1)
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise PipelineError("name_taken") from None
            raise

    async def list(self, scope: Scope, *, offset: int = 0, limit: int = 50) -> list[PipelineSummary]:
        validate_page(offset, limit)
        try:
            tenant, project, _ = self._ids(scope)
        except NotFoundError:
            return []
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} {_JOIN} "
                            "WHERE p.tenant_id = CAST(:t AS uuid) AND p.project_id = CAST(:p AS uuid) "
                            "AND p.deleted_at IS NULL AND r.revision = p.latest_revision "
                            "ORDER BY p.updated_at DESC, CAST(p.id AS text) DESC OFFSET :offset LIMIT :limit"
                        ),
                        {"t": tenant, "p": project, "offset": offset, "limit": limit},
                    )
                )
                .mappings()
                .all()
            )
        return [_summary(row) for row in rows]

    async def get(self, scope: Scope, pipeline_id: str) -> SavedPipeline:
        tenant, project, pid = self._ids(scope, pipeline_id)
        async with read(self._session) as session:
            return await self._fetch(session, {"t": tenant, "p": project, "id": pid}, None)

    async def get_revision(self, scope: Scope, pipeline_id: str, revision: int) -> SavedPipeline:
        tenant, project, pid = self._ids(scope, pipeline_id)
        if type(revision) is not int or not 1 <= revision <= 2_147_483_647:
            raise NotFoundError()
        async with read(self._session) as session:
            return await self._fetch(session, {"t": tenant, "p": project, "id": pid}, revision)

    async def add_revision(
        self, scope: Scope, pipeline_id: str, new: NewSavedPipeline, *, expected_revision: int, actor: str
    ) -> SavedPipeline:
        if type(expected_revision) is not int:
            raise ValueError("invalid expected revision")
        tenant, project, pid = self._ids(scope, pipeline_id)
        key = {"t": tenant, "p": project, "id": pid}
        now = datetime.now(UTC)
        try:
            async with write(self._session) as session:
                latest = (
                    await session.execute(
                        text(
                            "SELECT latest_revision FROM saved_pipelines "
                            "WHERE tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid) "
                            "AND id = CAST(:id AS uuid) AND deleted_at IS NULL FOR UPDATE"
                        ),
                        key,
                    )
                ).scalar_one_or_none()
                if latest is None:
                    raise NotFoundError()
                if latest != expected_revision:
                    raise PipelineError("revision_conflict")
                await session.execute(
                    text("""UPDATE saved_pipelines SET name = :name, description = :description,
                        latest_revision = :revision, updated_at = :now
                        WHERE tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid)
                        AND id = CAST(:id AS uuid)"""),
                    {**key, "name": new.name, "description": new.description, "revision": latest + 1, "now": now},
                )
                await self._insert_revision(session, key, latest + 1, new, actor, now)
                return await self._fetch(session, key, latest + 1)
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise PipelineError("name_taken") from None
            raise

    async def delete(self, scope: Scope, pipeline_id: str) -> None:
        tenant, project, pid = self._ids(scope, pipeline_id)
        async with write(self._session) as session:
            result = await session.execute(
                text(
                    "UPDATE saved_pipelines SET deleted_at = :now "
                    "WHERE tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid) "
                    "AND id = CAST(:id AS uuid) AND deleted_at IS NULL RETURNING id"
                ),
                {"t": tenant, "p": project, "id": pid, "now": datetime.now(UTC)},
            )
            if result.first() is None:
                raise NotFoundError()
