"""In-memory run event repository and the shared contract checks the SQL repository reuses."""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Protocol

from rag_foundry_domain.documents import Scope, new_id
from rag_foundry_domain.errors import RunEventError
from rag_foundry_domain.run_events import (
    EVENT_MAX_BYTES,
    RunEventRepository,
    StoredRunEvent,
    require_utc,
    validate_list_args,
)
from rag_foundry_domain.testing import make_scope


class InMemoryRunEventRepository:
    def __init__(self) -> None:
        self._events: dict[tuple[str, str, str], dict[int, StoredRunEvent]] = {}

    @staticmethod
    def _key(scope: Scope, run_id: str) -> tuple[str, str, str]:
        return (scope.tenant_id, scope.project_id, run_id)

    async def append(self, event: StoredRunEvent) -> None:
        require_utc(event.at)
        if type(event.seq) is not int or event.seq < 1:
            raise ValueError("invalid seq")
        if len(event.data_json.encode("utf-8", "replace")) > EVENT_MAX_BYTES:
            raise RunEventError("event_too_large")
        rows = self._events.setdefault(self._key(event.scope, event.run_id), {})
        if event.seq in rows:
            raise RunEventError("seq_conflict")
        rows[event.seq] = event

    async def list_after(self, scope: Scope, run_id: str, after_seq: int, limit: int = 100) -> list[StoredRunEvent]:
        validate_list_args(after_seq, limit)
        rows = self._events.get(self._key(scope, run_id), {})
        return [rows[seq] for seq in sorted(rows) if seq > after_seq][:limit]

    async def last(self, scope: Scope, run_id: str) -> StoredRunEvent | None:
        rows = self._events.get(self._key(scope, run_id), {})
        return rows[max(rows)] if rows else None


class RunEventRepoFactory(Protocol):
    def __call__(self) -> Awaitable[RunEventRepository]: ...


def make_event(scope: Scope, run_id: str, seq: int, data_json: str = "{}") -> StoredRunEvent:
    return StoredRunEvent(scope, run_id, seq, "step", datetime.now(UTC), data_json)


async def _code(awaitable: Awaitable[object]) -> str:
    try:
        await awaitable
    except RunEventError as error:
        return error.code
    raise AssertionError("RunEventError not raised")


async def check_event_scope_isolation(factory: RunEventRepoFactory) -> None:
    repo = await factory()
    owner = make_scope()
    other_project = Scope(tenant_id=owner.tenant_id, project_id=make_scope().project_id)
    other_tenant = make_scope()
    run_id = new_id()
    await repo.append(make_event(owner, run_id, 1))
    for foreign in (other_project, other_tenant):
        # another scope sees an unknown run: no events, no last event
        assert await repo.list_after(foreign, run_id, 0) == []
        assert await repo.last(foreign, run_id) is None
        # the same run id and seq under another scope is a separate stream, not a conflict
        await repo.append(make_event(foreign, run_id, 1))
    assert len(await repo.list_after(owner, run_id, 0)) == 1


async def check_event_order_and_paging(factory: RunEventRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    run_id = new_id()
    for seq in (3, 1, 2, 5, 4):
        await repo.append(make_event(scope, run_id, seq, f'{{"n":{seq}}}'))
    assert [e.seq for e in await repo.list_after(scope, run_id, 0)] == [1, 2, 3, 4, 5]
    assert [e.seq for e in await repo.list_after(scope, run_id, 2, 2)] == [3, 4]
    assert await repo.list_after(scope, run_id, 5) == []
    last = await repo.last(scope, run_id)
    assert last is not None and last.seq == 5 and last.data_json == '{"n":5}'
    assert await repo.last(scope, new_id()) is None
    for after, limit in ((-1, 10), (0, 0), (0, 501)):
        try:
            await repo.list_after(scope, run_id, after, limit)
        except ValueError:
            continue
        raise AssertionError("ValueError not raised")


async def check_event_conflict_and_size(factory: RunEventRepoFactory) -> None:
    repo = await factory()
    scope = make_scope()
    run_id = new_id()
    event = make_event(scope, run_id, 1, '{"a":1}')
    await repo.append(event)
    assert await _code(repo.append(make_event(scope, run_id, 1, '{"a":2}'))) == "seq_conflict"
    assert (await repo.list_after(scope, run_id, 0))[0] == event
    assert await repo.last(scope, run_id) == event
    big = make_event(scope, run_id, 2, "x" * EVENT_MAX_BYTES)
    await repo.append(big)
    assert await _code(repo.append(make_event(scope, run_id, 3, "x" * (EVENT_MAX_BYTES + 1)))) == "event_too_large"
    assert await repo.last(scope, run_id) == big


RUN_EVENT_REPOSITORY_CHECKS = (
    check_event_scope_isolation,
    check_event_order_and_paging,
    check_event_conflict_and_size,
)
