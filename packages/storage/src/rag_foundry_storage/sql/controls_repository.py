"""SQL implementation of the controls repository (ADR-0037)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from rag_foundry_domain.controls import (
    CONTROL_IDS,
    ProjectControl,
    UserControl,
    get_spec,
    validate_actor,
    validate_control_value,
)
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import ControlsError, NotFoundError
from rag_foundry_domain.run_usage import require_utc
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from rag_foundry_storage.sql._tx import read, write

_SCOPE = "tenant_id = CAST(:t AS uuid) AND project_id = CAST(:p AS uuid)"


def _uuid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _sqlstate(exc: IntegrityError) -> str | None:
    return getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)


def _ids(scope: Scope) -> dict[str, str] | None:
    tenant, project = _uuid(scope.tenant_id), _uuid(scope.project_id)
    return None if tenant is None or project is None else {"t": tenant, "p": project}


def _stored(control_id: str, raw: Any) -> bool | str:
    return validate_control_value(control_id, raw)


def _project_row(row: Any) -> ProjectControl:
    return ProjectControl(
        control_id=row["control_id"],
        value=_stored(row["control_id"], row["value"]),
        locked=row["locked"],
        version=row["version"],
        updated_by=row["updated_by"],
        updated_at=row["updated_at"].astimezone(UTC),
    )


def _user_row(row: Any) -> UserControl:
    return UserControl(
        control_id=row["control_id"],
        actor=row["actor"],
        value=_stored(row["control_id"], row["value"]),
        updated_at=row["updated_at"].astimezone(UTC),
    )


def _order(control_id: str) -> int:
    return CONTROL_IDS.index(control_id)


class SqlControlsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def project_values(self, scope: Scope) -> tuple[ProjectControl, ...]:
        params = _ids(scope)
        if params is None:
            return ()
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            "SELECT control_id, value, locked, version, updated_by, updated_at "
                            f"FROM project_controls WHERE {_SCOPE}"
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
        return tuple(sorted((_project_row(row) for row in rows), key=lambda r: _order(r.control_id)))

    async def user_values(self, scope: Scope, actor: str) -> tuple[UserControl, ...]:
        validate_actor(actor)
        params = _ids(scope)
        if params is None:
            return ()
        params["actor"] = actor
        async with read(self._session) as session:
            rows = (
                (
                    await session.execute(
                        text(
                            "SELECT control_id, actor, value, updated_at "
                            f"FROM user_controls WHERE {_SCOPE} AND actor = :actor"
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
        return tuple(sorted((_user_row(row) for row in rows), key=lambda r: _order(r.control_id)))

    async def set_project(
        self, scope: Scope, control_id: str, value: bool | str, *, locked: bool, actor: str, now: datetime
    ) -> ProjectControl:
        validate_control_value(control_id, value)
        validate_actor(actor)
        require_utc(now)
        if type(locked) is not bool:
            raise ValueError("locked must be a bool")
        params = _ids(scope)
        if params is None:
            raise NotFoundError()
        params |= {"cid": control_id, "value": json.dumps(value), "locked": locked, "actor": actor, "now": now}
        try:
            async with write(self._session) as session:
                row = (
                    (
                        await session.execute(
                            text("""INSERT INTO project_controls
                                (tenant_id, project_id, control_id, value, locked, version, updated_by, updated_at)
                                VALUES (CAST(:t AS uuid), CAST(:p AS uuid), :cid, CAST(:value AS jsonb), :locked, 1,
                                 :actor, :now)
                                ON CONFLICT (tenant_id, project_id, control_id) DO UPDATE SET
                                 value = EXCLUDED.value, locked = EXCLUDED.locked,
                                 version = project_controls.version + 1,
                                 updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at
                                RETURNING control_id, value, locked, version, updated_by, updated_at"""),
                            params,
                        )
                    )
                    .mappings()
                    .one()
                )
        except IntegrityError as exc:
            if _sqlstate(exc) == "23503":
                raise NotFoundError() from None
            raise
        return _project_row(row)

    async def clear_project(self, scope: Scope, control_id: str) -> bool:
        get_spec(control_id)
        params = _ids(scope)
        if params is None:
            return False
        params["cid"] = control_id
        async with write(self._session) as session:
            deleted = await session.scalar(
                text(f"DELETE FROM project_controls WHERE {_SCOPE} AND control_id = :cid RETURNING 1"), params
            )
        return deleted is not None

    async def set_user(
        self, scope: Scope, actor: str, control_id: str, value: bool | str, now: datetime
    ) -> UserControl:
        validate_control_value(control_id, value)
        validate_actor(actor)
        require_utc(now)
        if get_spec(control_id).project_only:
            raise ControlsError("not_user_overridable")
        params = _ids(scope)
        if params is None:
            raise NotFoundError()
        params |= {"actor": actor, "cid": control_id, "value": json.dumps(value), "now": now}
        try:
            async with write(self._session) as session:
                row = (
                    (
                        await session.execute(
                            text("""INSERT INTO user_controls
                                (tenant_id, project_id, actor, control_id, value, updated_at)
                                VALUES (CAST(:t AS uuid), CAST(:p AS uuid), :actor, :cid, CAST(:value AS jsonb), :now)
                                ON CONFLICT (tenant_id, project_id, actor, control_id) DO UPDATE SET
                                 value = EXCLUDED.value, updated_at = EXCLUDED.updated_at
                                RETURNING control_id, actor, value, updated_at"""),
                            params,
                        )
                    )
                    .mappings()
                    .one()
                )
        except IntegrityError as exc:
            if _sqlstate(exc) == "23503":
                raise NotFoundError() from None
            raise
        return _user_row(row)

    async def clear_user(self, scope: Scope, actor: str, control_id: str) -> bool:
        get_spec(control_id)
        validate_actor(actor)
        params = _ids(scope)
        if params is None:
            return False
        params |= {"actor": actor, "cid": control_id}
        async with write(self._session) as session:
            deleted = await session.scalar(
                text(f"DELETE FROM user_controls WHERE {_SCOPE} AND actor = :actor AND control_id = :cid RETURNING 1"),
                params,
            )
        return deleted is not None
