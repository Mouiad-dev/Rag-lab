"""Who may change which control, and the per-control state for the page (ADR-0037 D4, D5, D6, D9)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from rag_foundry_domain.controls import (
    CONTROL_IDS,
    CONTROLS,
    ProjectControl,
    StoredControl,
    UserControl,
    check_chunk_pair,
    get_spec,
    resolve_controls,
    validate_actor,
    validate_control_value,
)
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import ControlsError
from rag_foundry_domain.runtime_settings import IndexingSettings, RunSnapshot
from rag_foundry_domain.uow import UnitOfWorkFactory

Target = Literal["me", "project"]
PIECE_CONTROLS = ("piece_size", "piece_overlap")


@dataclass(frozen=True)
class ControlState:
    control_id: str
    value: bool | str | None
    source: str
    locked: bool
    project_value: bool | str | None
    user_value: bool | str | None
    runtime_value: float | int | None
    can_change: bool


def _stored(rows: tuple[ProjectControl, ...] | tuple[UserControl, ...]) -> list[StoredControl]:
    return [StoredControl(r.control_id, r.value, getattr(r, "locked", False)) for r in rows]


def _runtime_value(control_id: str, snapshot: RunSnapshot | None, indexing: IndexingSettings) -> float | int | None:
    if control_id == "creativity":
        return None if snapshot is None else snapshot.answer.temperature
    if control_id == "max_wait":
        return None if snapshot is None else snapshot.run.deadline_s
    if control_id == "piece_size":
        return indexing.c05_chunk_size
    if control_id == "piece_overlap":
        return indexing.c05_chunk_overlap
    return None


def _build_states(
    project: tuple[ProjectControl, ...],
    user: tuple[UserControl, ...],
    *,
    is_admin: bool,
    snapshot: RunSnapshot | None,
    indexing: IndexingSettings,
) -> tuple[ControlState, ...]:
    eff = resolve_controls(_stored(project), _stored(user))
    project_by_id = {r.control_id: r for r in project}
    user_by_id = {r.control_id: r for r in user}
    states = []
    for control_id in CONTROL_IDS:
        item = eff.items[control_id]
        spec = CONTROLS[control_id]
        proj, usr = project_by_id.get(control_id), user_by_id.get(control_id)
        runtime = _runtime_value(control_id, snapshot, indexing) if item.source == "unset" else None
        can_change = is_admin or (not spec.project_only and not item.locked)
        states.append(
            ControlState(
                control_id,
                item.value,
                item.source,
                item.locked,
                None if proj is None else proj.value,
                None if usr is None or spec.project_only else usr.value,
                runtime,
                can_change,
            )
        )
    return tuple(states)


def _chunk_pair(project: tuple[ProjectControl, ...], indexing: IndexingSettings) -> tuple[int, int]:
    by_id = {r.control_id: r.value for r in project}
    size = int(str(by_id["piece_size"])) if "piece_size" in by_id else indexing.c05_chunk_size
    overlap = int(str(by_id["piece_overlap"])) if "piece_overlap" in by_id else indexing.c05_chunk_overlap
    return size, overlap


def _pair_with(
    project: tuple[ProjectControl, ...], indexing: IndexingSettings, control_id: str, value: bool | str | None
) -> tuple[int, int]:
    """The effective pair after setting (or clearing, when value is None) one piece control."""
    size, overlap = _chunk_pair(project, indexing)
    if control_id == "piece_size":
        size = indexing.c05_chunk_size if value is None else int(str(value))
    elif control_id == "piece_overlap":
        overlap = indexing.c05_chunk_overlap if value is None else int(str(value))
    return size, overlap


class ControlsService:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow = uow_factory

    async def view(
        self,
        scope: Scope,
        *,
        actor: str,
        is_admin: bool,
        snapshot: RunSnapshot | None,
        indexing: IndexingSettings,
    ) -> tuple[ControlState, ...]:
        validate_actor(actor)
        async with self._uow(read_only=True) as uow:
            project = await uow.controls.project_values(scope)
            user = await uow.controls.user_values(scope, actor)
        return _build_states(project, user, is_admin=is_admin, snapshot=snapshot, indexing=indexing)

    async def set(
        self,
        scope: Scope,
        *,
        actor: str,
        is_admin: bool,
        control_id: str,
        target: Target,
        value: bool | str | None,
        locked: bool | None,
        now: datetime,
        indexing: IndexingSettings,
        snapshot: RunSnapshot | None = None,
    ) -> tuple[tuple[ControlState, ...], bool]:
        """Write one value (or only change the lock when value is None). Returns (states, reindex_needed)."""
        validate_actor(actor)
        spec = get_spec(control_id)
        if target not in ("me", "project"):
            raise ControlsError("forbidden")
        if target == "project" and not is_admin:
            raise ControlsError("forbidden")
        if locked is not None and (target != "project" or type(locked) is not bool):
            raise ControlsError("forbidden")
        if value is None and (target != "project" or locked is None):
            raise ControlsError("invalid_control_value")
        if value is not None:
            validate_control_value(control_id, value)
        async with self._uow() as uow:
            project = await uow.controls.project_values(scope)
            by_id = {r.control_id: r for r in project}
            old_pair = _chunk_pair(project, indexing)
            if target == "me":
                existing = by_id.get(control_id)
                if existing is not None and existing.locked:
                    raise ControlsError("control_locked")
                if spec.project_only:
                    raise ControlsError("not_user_overridable")
                if spec.kind == "money":
                    limit = existing.value if existing is not None else spec.default
                    if Decimal(str(value)) > Decimal(str(limit)):
                        raise ControlsError("above_project_limit")
                await uow.controls.set_user(scope, actor, control_id, value, now)  # type: ignore[arg-type]
            else:
                existing = by_id.get(control_id)
                new_value = value
                no_row_unlock = value is None and existing is None and locked is False
                if new_value is None:
                    new_value = existing.value if existing is not None else self._effective(project, control_id)
                    if new_value is None:
                        new_value = self._runtime_choice(control_id, indexing)
                    validate_control_value(control_id, new_value)
                new_locked = locked if locked is not None else (existing.locked if existing is not None else False)
                if control_id in PIECE_CONTROLS:
                    check_chunk_pair(*_pair_with(project, indexing, control_id, new_value))
                if not no_row_unlock:
                    await uow.controls.set_project(
                        scope, control_id, new_value, locked=new_locked, actor=actor, now=now
                    )
            project = await uow.controls.project_values(scope)
            user = await uow.controls.user_values(scope, actor)
            await uow.commit()
        reindex = _chunk_pair(project, indexing) != old_pair
        return _build_states(project, user, is_admin=is_admin, snapshot=snapshot, indexing=indexing), reindex

    async def clear(
        self,
        scope: Scope,
        *,
        actor: str,
        is_admin: bool,
        control_id: str,
        target: Target,
        indexing: IndexingSettings,
        now: datetime | None = None,
        snapshot: RunSnapshot | None = None,
    ) -> tuple[tuple[ControlState, ...], bool]:
        validate_actor(actor)
        spec = get_spec(control_id)
        if target not in ("me", "project"):
            raise ControlsError("forbidden")
        if target == "project" and not is_admin:
            raise ControlsError("forbidden")
        async with self._uow() as uow:
            project = await uow.controls.project_values(scope)
            old_pair = _chunk_pair(project, indexing)
            if target == "me":
                existing = {r.control_id: r for r in project}.get(control_id)
                if existing is not None and existing.locked:
                    raise ControlsError("control_locked")
                if spec.project_only:
                    raise ControlsError("not_user_overridable")
                await uow.controls.clear_user(scope, actor, control_id)
            else:
                if control_id in PIECE_CONTROLS:
                    check_chunk_pair(*_pair_with(project, indexing, control_id, None))
                await uow.controls.clear_project(scope, control_id)
            project = await uow.controls.project_values(scope)
            user = await uow.controls.user_values(scope, actor)
            await uow.commit()
        reindex = _chunk_pair(project, indexing) != old_pair
        return _build_states(project, user, is_admin=is_admin, snapshot=snapshot, indexing=indexing), reindex

    @staticmethod
    def _effective(project: tuple[ProjectControl, ...], control_id: str) -> bool | str | None:
        return resolve_controls(_stored(project), []).items[control_id].value

    @staticmethod
    def _runtime_choice(control_id: str, indexing: IndexingSettings) -> str | None:
        if control_id == "piece_size":
            return str(indexing.c05_chunk_size)
        if control_id == "piece_overlap":
            return str(indexing.c05_chunk_overlap)
        return None


class ControlsMonthlyCap:
    """MonthlyCapSource: the stored project monthly cap, default 0 (project rows only)."""

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow = uow_factory

    async def monthly_cap(self, scope: Scope) -> Decimal | None:
        async with self._uow(read_only=True) as uow:
            project = await uow.controls.project_values(scope)
        return resolve_controls(_stored(project), []).month_cap_usd
