"""In-memory saved pipeline repository and the shared contract checks the SQL repository reuses."""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from rag_foundry_domain.documents import Scope, new_id
from rag_foundry_domain.errors import NotFoundError, PipelineError
from rag_foundry_domain.pipelines import (
    NewSavedPipeline,
    PipelineRepository,
    PipelineSummary,
    SavedPipeline,
    validate_page,
)
from rag_foundry_domain.testing import make_scope


@dataclass
class _Record:
    tenant_id: str
    project_id: str
    created_by: str
    created_at: datetime
    revisions: list[SavedPipeline] = field(default_factory=list)
    deleted: bool = False


class InMemoryPipelineRepository:
    def __init__(self) -> None:
        self._records: dict[str, _Record] = {}

    def _find(self, scope: Scope, pipeline_id: str) -> _Record:
        record = self._records.get(pipeline_id) if isinstance(pipeline_id, str) else None
        if (
            record is None
            or record.deleted
            or record.tenant_id != scope.tenant_id
            or record.project_id != scope.project_id
        ):
            raise NotFoundError()
        return record

    def _name_taken(self, scope: Scope, name: str, *, except_id: str | None = None) -> bool:
        folded = unicodedata.normalize("NFC", name)
        return any(
            pid != except_id
            and not rec.deleted
            and rec.tenant_id == scope.tenant_id
            and rec.project_id == scope.project_id
            and rec.revisions[-1].name == folded
            for pid, rec in self._records.items()
        )

    @staticmethod
    def _revision(
        record: _Record, pipeline_id: str, revision: int, new: NewSavedPipeline, now: datetime, actor: str
    ) -> SavedPipeline:
        return SavedPipeline(
            id=pipeline_id,
            tenant_id=record.tenant_id,
            project_id=record.project_id,
            revision=revision,
            name=new.name,
            description=new.description,
            spec_json=new.spec_json,
            spec_schema_version=new.spec_schema_version,
            spec_sha256=new.spec_sha256,
            created_by=record.created_by,
            updated_by=actor,
            created_at=record.created_at,
            updated_at=now,
        )

    async def create(self, scope: Scope, new: NewSavedPipeline, *, actor: str) -> SavedPipeline:
        if self._name_taken(scope, new.name):
            raise PipelineError("name_taken")
        now = datetime.now(UTC)
        pipeline_id = new_id()
        record = _Record(scope.tenant_id, scope.project_id, actor, now)
        record.revisions.append(self._revision(record, pipeline_id, 1, new, now, actor))
        self._records[pipeline_id] = record
        return record.revisions[-1]

    async def list(self, scope: Scope, *, offset: int = 0, limit: int = 50) -> list[PipelineSummary]:
        validate_page(offset, limit)
        latest = [
            rec.revisions[-1]
            for rec in self._records.values()
            if not rec.deleted and rec.tenant_id == scope.tenant_id and rec.project_id == scope.project_id
        ]
        latest.sort(key=lambda row: (row.updated_at, row.id), reverse=True)
        return [
            PipelineSummary(
                id=row.id,
                tenant_id=row.tenant_id,
                project_id=row.project_id,
                revision=row.revision,
                name=row.name,
                description=row.description,
                spec_schema_version=row.spec_schema_version,
                spec_sha256=row.spec_sha256,
                created_by=row.created_by,
                updated_by=row.updated_by,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in latest[offset : offset + limit]
        ]

    async def get(self, scope: Scope, pipeline_id: str) -> SavedPipeline:
        return self._find(scope, pipeline_id).revisions[-1]

    async def get_revision(self, scope: Scope, pipeline_id: str, revision: int) -> SavedPipeline:
        record = self._find(scope, pipeline_id)
        if type(revision) is not int or not 1 <= revision <= len(record.revisions):
            raise NotFoundError()
        return record.revisions[revision - 1]

    async def add_revision(
        self, scope: Scope, pipeline_id: str, new: NewSavedPipeline, *, expected_revision: int, actor: str
    ) -> SavedPipeline:
        if type(expected_revision) is not int:
            raise ValueError("invalid expected revision")
        record = self._find(scope, pipeline_id)
        if expected_revision != record.revisions[-1].revision:
            raise PipelineError("revision_conflict")
        if self._name_taken(scope, new.name, except_id=pipeline_id):
            raise PipelineError("name_taken")
        row = self._revision(record, pipeline_id, len(record.revisions) + 1, new, datetime.now(UTC), actor)
        record.revisions.append(row)
        return row

    async def delete(self, scope: Scope, pipeline_id: str) -> None:
        self._find(scope, pipeline_id).deleted = True


class PipelineRepoFactory(Protocol):
    def __call__(self) -> Awaitable[PipelineRepository]: ...


ACTOR = "test-actor"


def make_new_pipeline(name: str = "pipe", *, tag: str = "a", description: str = "") -> NewSavedPipeline:
    spec = f'{{"tag":"{tag}"}}'
    return NewSavedPipeline(
        name=name,
        description=description,
        spec_json=spec,
        spec_schema_version=1,
        spec_sha256=hashlib.sha256(spec.encode("utf-8")).hexdigest(),
    )


async def _raises(awaitable: Awaitable[object], expected: type[Exception]) -> Exception:
    try:
        await awaitable
    except expected as error:
        return error
    raise AssertionError(f"{expected.__name__} not raised")


async def _not_found(awaitable: Awaitable[object]) -> str:
    error = await _raises(awaitable, NotFoundError)
    return f"{error.code}:{error.message}"


async def _code(awaitable: Awaitable[object]) -> str:
    return (await _raises(awaitable, PipelineError)).code


async def check_scope_isolation(factory: PipelineRepoFactory) -> None:
    repo = await factory()
    owner = make_scope()
    other_project = Scope(tenant_id=owner.tenant_id, project_id=make_scope().project_id)
    other_tenant = make_scope()
    created = await repo.create(owner, make_new_pipeline("secret"), actor=ACTOR)
    unknown = await _not_found(repo.get(owner, new_id()))
    for foreign in (other_project, other_tenant):
        assert await repo.list(foreign) == []
        assert await _not_found(repo.get(foreign, created.id)) == unknown
        assert await _not_found(repo.get_revision(foreign, created.id, 1)) == unknown
        assert (
            await _not_found(
                repo.add_revision(foreign, created.id, make_new_pipeline("x"), expected_revision=1, actor=ACTOR)
            )
            == unknown
        )
        assert await _not_found(repo.delete(foreign, created.id)) == unknown
    assert (await repo.get(owner, created.id)).revision == 1


async def check_revisions(factory: PipelineRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    first = await repo.create(scope, make_new_pipeline("p", tag="one", description="d1"), actor=ACTOR)
    assert first.revision == 1
    assert (first.tenant_id, first.project_id, first.created_by) == (scope.tenant_id, scope.project_id, ACTOR)
    second = await repo.add_revision(
        scope, first.id, make_new_pipeline("p", tag="two"), expected_revision=1, actor="someone-else"
    )
    assert (second.revision, second.id) == (2, first.id)
    assert await repo.get(scope, first.id) == second
    assert await repo.get_revision(scope, first.id, 2) == second
    old = await repo.get_revision(scope, first.id, 1)
    assert old == first
    assert (first.updated_by, second.updated_by, second.created_by) == (ACTOR, "someone-else", ACTOR)
    assert old.updated_by == ACTOR
    assert old.spec_json != second.spec_json
    assert (
        await _code(
            repo.add_revision(scope, first.id, make_new_pipeline("p", tag="x"), expected_revision=1, actor=ACTOR)
        )
        == "revision_conflict"
    )
    assert (
        await _code(
            repo.add_revision(scope, first.id, make_new_pipeline("p", tag="x"), expected_revision=5, actor=ACTOR)
        )
        == "revision_conflict"
    )
    assert (await repo.get(scope, first.id)).revision == 2
    await _raises(
        repo.add_revision(scope, first.id, make_new_pipeline("p"), expected_revision=True, actor=ACTOR), ValueError
    )
    for missing in (0, 3, -1):
        await _not_found(repo.get_revision(scope, first.id, missing))


async def check_names(factory: PipelineRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    other_project = Scope(tenant_id=scope.tenant_id, project_id=make_scope().project_id)
    composed, decomposed = "café", "café"
    first = await repo.create(scope, make_new_pipeline(composed), actor=ACTOR)
    for name in (composed, decomposed):
        assert await _code(repo.create(scope, make_new_pipeline(name), actor=ACTOR)) == "name_taken"
    await repo.create(other_project, make_new_pipeline(composed), actor=ACTOR)
    second = await repo.create(scope, make_new_pipeline("other"), actor=ACTOR)
    assert (
        await _code(
            repo.add_revision(scope, second.id, make_new_pipeline(decomposed), expected_revision=1, actor=ACTOR)
        )
        == "name_taken"
    )
    same = await repo.add_revision(scope, first.id, make_new_pipeline(decomposed), expected_revision=1, actor=ACTOR)
    assert same.name == composed
    await repo.delete(scope, first.id)
    reused = await repo.create(scope, make_new_pipeline(composed), actor=ACTOR)
    assert reused.id != first.id


async def check_soft_delete(factory: PipelineRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    created = await repo.create(scope, make_new_pipeline("gone"), actor=ACTOR)
    keep = await repo.create(scope, make_new_pipeline("keep"), actor=ACTOR)
    await repo.delete(scope, created.id)
    await _not_found(repo.get(scope, created.id))
    await _not_found(repo.get_revision(scope, created.id, 1))
    await _not_found(repo.add_revision(scope, created.id, make_new_pipeline("gone"), expected_revision=1, actor=ACTOR))
    await _not_found(repo.delete(scope, created.id))
    assert [row.id for row in await repo.list(scope)] == [keep.id]


async def check_paging_and_order(factory: PipelineRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    ids = [(await repo.create(scope, make_new_pipeline(f"p{i}"), actor=ACTOR)).id for i in range(5)]
    await repo.add_revision(scope, ids[0], make_new_pipeline("p0", tag="b"), expected_revision=1, actor=ACTOR)
    rows = await repo.list(scope, limit=100)
    assert sorted(row.id for row in rows) == sorted(ids)
    keys = [(row.updated_at, row.id) for row in rows]
    assert keys == sorted(keys, reverse=True)
    # The revised pipeline has the newest updated_at. On Windows the clock is coarse, so later
    # creates can share that timestamp; the id tie-break then decides, so compare timestamps.
    revised = next(row for row in rows if row.id == ids[0])
    assert revised.revision == 2 and revised.updated_at == rows[0].updated_at
    assert revised.updated_by == ACTOR
    assert not hasattr(rows[0], "spec_json")
    paged = [row.id for row in await repo.list(scope, offset=0, limit=2)]
    paged += [row.id for row in await repo.list(scope, offset=2, limit=2)]
    paged += [row.id for row in await repo.list(scope, offset=4, limit=2)]
    assert paged == [row.id for row in rows]
    assert await repo.list(scope, offset=10) == []
    for limit in (0, 101, -1):
        await _raises(repo.list(scope, limit=limit), ValueError)
    await _raises(repo.list(scope, offset=-1), ValueError)


PIPELINE_REPOSITORY_CHECKS = (
    check_scope_isolation,
    check_revisions,
    check_names,
    check_soft_delete,
    check_paging_and_order,
)
