"""In-memory experiment run repository and the shared contract checks the SQL repository reuses."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from rag_foundry_domain.documents import Scope, new_id
from rag_foundry_domain.errors import ExperimentError, NotFoundError
from rag_foundry_domain.experiments import (
    ExperimentRun,
    ExperimentRunRepository,
    ExperimentRunSummary,
    ExperimentTechnique,
    NewExperimentRun,
    parse_experiment_id,
    results_sha256_of,
    validate_list_args,
)
from rag_foundry_domain.testing import make_scope


class InMemoryExperimentRunRepository:
    def __init__(self) -> None:
        self._rows: list[ExperimentRun] = []

    async def record(self, scope: Scope, new: NewExperimentRun, now: datetime) -> ExperimentRun:
        digest = new.results_sha256
        for row in self._rows:
            if row.scope == scope and row.results_sha256 == digest:
                return row
        row = ExperimentRun(
            id=new_id(),
            scope=scope,
            results_sha256=digest,
            recorded_at=now,
            **dict(new),
        )
        self._rows.append(row)
        return row

    async def list_runs(
        self, scope: Scope, *, limit: int = 50, before: tuple[datetime, str] | None = None
    ) -> tuple[ExperimentRunSummary, ...]:
        validate_list_args(limit, before)
        rows = [row for row in self._rows if row.scope == scope]
        rows.sort(key=lambda row: (row.recorded_at, row.id), reverse=True)
        if before is not None:
            rows = [row for row in rows if (row.recorded_at, row.id) < before]
        return tuple(row.summary() for row in rows[:limit])

    async def get(self, scope: Scope, id: str) -> ExperimentRun:
        canonical = parse_experiment_id(id)
        for row in self._rows:
            if canonical is not None and row.id == canonical and row.scope == scope:
                return row
        raise NotFoundError()


class ExperimentRepoFactory(Protocol):
    def __call__(self) -> Awaitable[ExperimentRunRepository]: ...


BASE_TIME = datetime(2026, 1, 1, tzinfo=UTC)
RESULTS_LIMIT = 4_194_304


def make_new_experiment_run(
    tag: str = "a", *, run_id: str = "run-0123456789abcdef", results_json: str | None = None
) -> NewExperimentRun:
    return NewExperimentRun(
        run_id=run_id,
        dataset_id="dataset-1",
        dataset_version="v1",
        code_version="abc1234",
        techniques=(ExperimentTechnique(label="baseline", technique_id="T-001"),),
        splits=("dev",),
        results_json=results_json if results_json is not None else f'{{"tag":"{tag}"}}',
        recorded_by="test-actor",
    )


async def _not_found(awaitable: Awaitable[object]) -> str:
    try:
        await awaitable
    except NotFoundError as error:
        return f"{error.code}:{error.message}"
    raise AssertionError("NotFoundError not raised")


async def _value_error(awaitable: Awaitable[object]) -> None:
    try:
        await awaitable
    except ValueError:
        return
    raise AssertionError("ValueError not raised")


async def check_scope_isolation(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    owner, other = make_scope(), make_scope()
    mine = await repo.record(owner, make_new_experiment_run("mine"), BASE_TIME)
    theirs = await repo.record(other, make_new_experiment_run("theirs"), BASE_TIME)
    assert await repo.list_runs(other) == (theirs.summary(),)
    assert await repo.list_runs(owner) == (mine.summary(),)
    unknown = await _not_found(repo.get(owner, new_id()))
    assert await _not_found(repo.get(other, mine.id)) == unknown
    assert await _not_found(repo.get(owner, theirs.id)) == unknown
    assert (await repo.get(owner, mine.id)) == mine
    same = await repo.record(other, make_new_experiment_run("mine"), BASE_TIME)
    assert same.id != mine.id and same.scope == other


async def check_idempotent_record(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    first = await repo.record(scope, make_new_experiment_run("x"), BASE_TIME)
    again = await repo.record(scope, make_new_experiment_run("x"), BASE_TIME + timedelta(hours=1))
    assert again == first
    assert again.recorded_at == BASE_TIME
    assert first.results_sha256 == results_sha256_of('{"tag":"x"}')
    assert len(await repo.list_runs(scope)) == 1


async def check_same_run_id_different_results(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    one = await repo.record(scope, make_new_experiment_run("one"), BASE_TIME)
    two = await repo.record(scope, make_new_experiment_run("two"), BASE_TIME + timedelta(seconds=1))
    assert one.run_id == two.run_id and one.id != two.id
    assert (await repo.get(scope, one.id)).results_json == '{"tag":"one"}'
    assert (await repo.get(scope, two.id)).results_json == '{"tag":"two"}'
    assert len(await repo.list_runs(scope)) == 2


async def check_ordering_and_ties(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    older = await repo.record(scope, make_new_experiment_run("old"), BASE_TIME)
    tie_time = BASE_TIME + timedelta(hours=1)
    tied = [await repo.record(scope, make_new_experiment_run(f"t{i}"), tie_time) for i in range(3)]
    newest = await repo.record(scope, make_new_experiment_run("new"), BASE_TIME + timedelta(hours=2))
    rows = await repo.list_runs(scope)
    keys = [(row.recorded_at, row.id) for row in rows]
    assert keys == sorted(keys, reverse=True)
    assert rows[0].id == newest.id and rows[-1].id == older.id
    assert [row.id for row in rows[1:4]] == sorted((row.id for row in tied), reverse=True)
    assert not hasattr(rows[0], "results_json")


async def check_cursor_paging(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    for i in range(5):
        await repo.record(scope, make_new_experiment_run(f"p{i}"), BASE_TIME + timedelta(hours=i // 2))
    full = await repo.list_runs(scope, limit=100)
    assert len(full) == 5
    collected: list[ExperimentRunSummary] = []
    before = None
    while True:
        page = await repo.list_runs(scope, limit=2, before=before)
        if not page:
            break
        assert len(page) <= 2
        collected.extend(page)
        before = (page[-1].recorded_at, page[-1].id)
    assert tuple(collected) == full


async def check_limit_bounds(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    await repo.record(scope, make_new_experiment_run(), BASE_TIME)
    for limit in (0, -1, 101):
        await _value_error(repo.list_runs(scope, limit=limit))
    assert len(await repo.list_runs(scope, limit=1)) == 1
    assert len(await repo.list_runs(scope, limit=100)) == 1


async def check_malformed_id_not_found(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    row = await repo.record(scope, make_new_experiment_run(), BASE_TIME)
    unknown = await _not_found(repo.get(scope, new_id()))
    for bad in ("", "nope", "../x", row.id.upper(), row.id + "0", "0" * 36):
        assert await _not_found(repo.get(scope, bad)) == unknown
    assert (await repo.get(scope, row.id)) == row


async def check_size_limit(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    frame = len('{"x":""}')
    at_limit = '{"x":"' + "a" * (RESULTS_LIMIT - frame) + '"}'
    assert len(at_limit.encode()) == RESULTS_LIMIT
    stored = await repo.record(scope, make_new_experiment_run(results_json=at_limit), BASE_TIME)
    assert stored.results_json == at_limit
    try:
        make_new_experiment_run(results_json=at_limit + " ")
    except ExperimentError as error:
        assert error.code == "experiment_results_too_large"
    else:
        raise AssertionError("ExperimentError not raised")


async def check_cursor_validation(factory: ExperimentRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    row = await repo.record(scope, make_new_experiment_run(), BASE_TIME)
    await _value_error(repo.list_runs(scope, before=(datetime(2026, 1, 2), row.id)))  # naive datetime
    for bad in ("", "nope", row.id.upper(), "0" * 36):
        await _value_error(repo.list_runs(scope, before=(BASE_TIME, bad)))
    assert await repo.list_runs(scope, before=(BASE_TIME, row.id)) == ()


async def check_concurrent_idempotent_record(factory: ExperimentRepoFactory) -> None:
    first, second = await factory(), await factory()
    scope = make_scope()
    new = make_new_experiment_run("concurrent")
    a, b = await asyncio.gather(
        first.record(scope, new, BASE_TIME), second.record(scope, new, BASE_TIME + timedelta(seconds=1))
    )
    assert a.id == b.id and a == b
    assert len(await first.list_runs(scope)) == 1


EXPERIMENT_REPOSITORY_CHECKS = (
    check_scope_isolation,
    check_idempotent_record,
    check_same_run_id_different_results,
    check_ordering_and_ties,
    check_cursor_paging,
    check_limit_bounds,
    check_malformed_id_not_found,
    check_size_limit,
    check_cursor_validation,
    check_concurrent_idempotent_record,
)
