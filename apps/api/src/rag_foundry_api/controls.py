"""User controls: read effective values, change your own, admins change project values and locks (ADR-0037)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import FastAPI, Query
from rag_foundry_contracts.controls import (
    ControlItemView,
    ControlsView,
    ControlsWriteResult,
    ControlWrite,
    NextQuestionEstimateView,
)
from rag_foundry_domain.controls import CONTROLS
from rag_foundry_domain.controls_service import ControlsService, ControlState
from rag_foundry_domain.settings_store import RuntimeSettingsService

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import ClockDep, RunsDep, RuntimeDep, UowDep
from rag_foundry_api.errors import api_error
from rag_foundry_api.runs import estimate_view


def _text(value: float | int | None) -> str | None:
    return None if value is None else str(value)


def _item(state: ControlState) -> ControlItemView:
    spec = CONTROLS[state.control_id]
    return ControlItemView(
        id=state.control_id,
        group=spec.group,
        kind=spec.kind,
        value=state.value,
        default=spec.default,
        choices=list(spec.choices),
        max_usd=None if spec.max_value is None else format(spec.max_value, "f"),
        source=state.source,  # type: ignore[arg-type]
        locked=state.locked,
        project_value=state.project_value,
        user_value=state.user_value,
        runtime_value=_text(state.runtime_value),
        project_only=spec.project_only,
        applies=spec.applies,
        can_change=state.can_change,
    )


def _items(states: tuple[ControlState, ...]) -> list[ControlItemView]:
    return [_item(s) for s in states]


def _require_uow(uow: UowDep):
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return uow


async def _settings(uow, runtime, scope):
    base, file_keys = runtime
    async with uow(read_only=True) as unit:
        service = RuntimeSettingsService(base, file_keys=file_keys, repo=unit.settings)
        return await service.run_snapshot(scope), await service.indexing(scope)


async def get_controls(project_id: str, auth: Auth, uow: UowDep, runtime: RuntimeDep) -> ControlsView:
    scope = auth.scope_for(project_id)
    uow = _require_uow(uow)
    is_admin = "admin" in auth.roles
    snapshot, indexing = await _settings(uow, runtime, scope)
    states = await ControlsService(uow).view(
        scope, actor=auth.actor_id, is_admin=is_admin, snapshot=snapshot, indexing=indexing
    )
    return ControlsView(can_admin=is_admin, items=_items(states))


async def put_control(
    project_id: str,
    control_id: str,
    body: ControlWrite,
    auth: Auth,
    uow: UowDep,
    runtime: RuntimeDep,
    clock: ClockDep,
) -> ControlsWriteResult:
    scope = auth.scope_for(project_id)
    uow = _require_uow(uow)
    is_admin = "admin" in auth.roles
    snapshot, indexing = await _settings(uow, runtime, scope)
    states, reindex = await ControlsService(uow).set(
        scope,
        actor=auth.actor_id,
        is_admin=is_admin,
        control_id=control_id,
        target=body.target,
        value=body.value,
        locked=body.locked,
        now=clock(),
        indexing=indexing,
        snapshot=snapshot,
    )
    return ControlsWriteResult(can_admin=is_admin, items=_items(states), reindex_needed=reindex)


async def delete_control(
    project_id: str,
    control_id: str,
    auth: Auth,
    uow: UowDep,
    runtime: RuntimeDep,
    clock: ClockDep,
    target: Annotated[Literal["me", "project"], Query()] = "me",
) -> ControlsView:
    scope = auth.scope_for(project_id)
    uow = _require_uow(uow)
    is_admin = "admin" in auth.roles
    snapshot, indexing = await _settings(uow, runtime, scope)
    states, _ = await ControlsService(uow).clear(
        scope,
        actor=auth.actor_id,
        is_admin=is_admin,
        control_id=control_id,
        target=target,
        indexing=indexing,
        now=clock(),
        snapshot=snapshot,
    )
    return ControlsView(can_admin=is_admin, items=_items(states))


async def get_next_question_estimate(
    project_id: str,
    auth: Auth,
    runner: RunsDep,
    uow: UowDep,
    index_version_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> NextQuestionEstimateView:
    scope = auth.scope_for(project_id)
    if runner is None or uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    result = await runner.estimate_next(scope, actor=auth.actor_id, index_version_id=index_version_id)
    chat, embed = runner.model_profiles()
    # `paid_calls_off` is the gate's refusal for exactly this case: a non-local profile while paid models are off.
    nonlocal_profile = chat.capabilities.local is not True or embed.capabilities.local is not True
    online = nonlocal_profile and result.blocked_reason != "paid_calls_off"
    return NextQuestionEstimateView(
        estimate=estimate_view(result), data_location="online" if online else "this_computer"
    )


def register_controls_routes(app: FastAPI) -> None:
    base = "/api/v1/projects/{project_id}/controls"
    app.add_api_route(base, get_controls, methods=["GET"], response_model=ControlsView)
    app.add_api_route(
        base + "/estimate", get_next_question_estimate, methods=["GET"], response_model=NextQuestionEstimateView
    )
    app.add_api_route(base + "/{control_id}", put_control, methods=["PUT"], response_model=ControlsWriteResult)
    app.add_api_route(base + "/{control_id}", delete_control, methods=["DELETE"], response_model=ControlsView)
