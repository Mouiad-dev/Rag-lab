"""SQL implementation of the run event repository (ADR-0029)."""

from __future__ import annotations

import uuid
from typing import Any

from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import RunEventError
from rag_foundry_domain.run_events import EVENT_MAX_BYTES, StoredRunEvent, require_utc, validate_list_args
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write

_COLUMNS = "tenant_id, project_id, run_id, seq, type, at, data_json"


def _uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _sqlstate(exc: IntegrityError) -> str | None:
    return getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)


def _event(row: Any) -> StoredRunEvent:
    return StoredRunEvent(
        scope=Scope(tenant_id=str(row["tenant_id"]), project_id=str(row["project_id"])),
        run_id=row["run_id"],
        seq=row["seq"],
        type=row["type"],
        at=row["at"],
        data_json=row["data_json"],
    )


class SqlRunEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(self, event: StoredRunEvent) -> None:
        require_utc(event.at)
        if type(event.seq) is not int or not 1 <= event.seq <= 2_147_483_647:
            raise ValueError("invalid seq")
        if not isinstance(event.run_id, str) or not 1 <= len(event.run_id) <= 64:
            raise ValueError("invalid run id")
        if not isinstance(event.type, str) or not 1 <= len(event.type) <= 32:
            raise ValueError("invalid event type")
        if len(event.data_json.encode("utf-8", "replace")) > EVENT_MAX_BYTES:
            raise RunEventError("event_too_large")
        tenant, project = _uuid(event.scope.tenant_id), _uuid(event.scope.project_id)
        if tenant is None or project is None:
            raise ValueError("invalid scope")
        try:
            # write() opens a savepoint, so a unique violation does not abort the outer transaction.
            async with write(self._session) as session:
                await session.execute(
                    text(f"""INSERT INTO run_events ({_COLUMNS})
                        VALUES (CAST(:t AS uuid), CAST(:p AS uuid), :run_id, :seq, :type, :at, :data)"""),
                    {
                        "t": tenant,
                        "p": project,
                        "run_id": event.run_id,
                        "seq": event.seq,
                        "type": event.type,
                        "at": event.at,
                        "data": event.data_json,
                    },
                )
        except IntegrityError as exc:
            state = _sqlstate(exc)
            if state == "23505":
                raise RunEventError("seq_conflict") from None
            if state == "23514":
                raise RunEventError("event_too_large") from None
            raise

    async def list_after(self, scope: Scope, run_id: str, after_seq: int, limit: int = 100) -> list[StoredRunEvent]:
        validate_list_args(after_seq, limit)
        tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
        if tenant is None or project is None or not isinstance(run_id, str):
            return []
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM run_events "
                            "WHERE tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid) "
                            "AND run_id = :run_id AND seq > :after ORDER BY seq ASC LIMIT :limit"
                        ),
                        {"t": tenant, "p": project, "run_id": run_id, "after": after_seq, "limit": limit},
                    )
                )
                .mappings()
                .all()
            )
        return [_event(row) for row in rows]

    async def last(self, scope: Scope, run_id: str) -> StoredRunEvent | None:
        tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
        if tenant is None or project is None or not isinstance(run_id, str):
            return None
        async with read(self._session) as session:
            row = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM run_events "
                            "WHERE tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid) "
                            "AND run_id = :run_id ORDER BY seq DESC LIMIT 1"
                        ),
                        {"t": tenant, "p": project, "run_id": run_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
        return None if row is None else _event(row)
