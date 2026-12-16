"""In-memory controls repository and reusable contract checks."""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from rag_foundry_domain.controls import (
    CONTROL_IDS,
    ControlsRepository,
    ProjectControl,
    UserControl,
    get_spec,
    validate_actor,
    validate_control_value,
)
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import ControlsError
from rag_foundry_domain.run_usage import require_utc
from rag_foundry_domain.testing import make_scope

BASE_TIME = datetime(2026, 1, 1, tzinfo=UTC)


def _order(control_id: str) -> int:
    return CONTROL_IDS.index(control_id)


class InMemoryControlsRepository:
    def __init__(self) -> None:
        self._project: dict[tuple[Scope, str], ProjectControl] = {}
        self._user: dict[tuple[Scope, str, str], UserControl] = {}

    async def project_values(self, scope: Scope) -> tuple[ProjectControl, ...]:
        rows = [row for (s, _), row in self._project.items() if s == scope]
        return tuple(sorted(rows, key=lambda r: _order(r.control_id)))

    async def user_values(self, scope: Scope, actor: str) -> tuple[UserControl, ...]:
        validate_actor(actor)
        rows = [row for (s, a, _), row in self._user.items() if s == scope and a == actor]
        return tuple(sorted(rows, key=lambda r: _order(r.control_id)))

    async def set_project(
        self, scope: Scope, control_id: str, value: bool | str, *, locked: bool, actor: str, now: datetime
    ) -> ProjectControl:
        validate_control_value(control_id, value)
        validate_actor(actor)
        require_utc(now)
        if type(locked) is not bool:
            raise ValueError("locked must be a bool")
        old = self._project.get((scope, control_id))
        row = ProjectControl(control_id, value, locked, (old.version if old else 0) + 1, actor, now)
        self._project[(scope, control_id)] = row
        return row

    async def clear_project(self, scope: Scope, control_id: str) -> bool:
        get_spec(control_id)
        return self._project.pop((scope, control_id), None) is not None

    async def set_user(
        self, scope: Scope, actor: str, control_id: str, value: bool | str, now: datetime
    ) -> UserControl:
        validate_control_value(control_id, value)
        validate_actor(actor)
        require_utc(now)
        if get_spec(control_id).project_only:
            raise ControlsError("not_user_overridable")
        row = UserControl(control_id, actor, value, now)
        self._user[(scope, actor, control_id)] = row
        return row

    async def clear_user(self, scope: Scope, actor: str, control_id: str) -> bool:
        get_spec(control_id)
        validate_actor(actor)
        return self._user.pop((scope, actor, control_id), None) is not None


class ControlsRepoFactory(Protocol):
    def __call__(self) -> Awaitable[ControlsRepository]: ...


async def _raises_controls(awaitable: Awaitable[object], code: str) -> None:
    try:
        await awaitable
    except ControlsError as error:
        assert error.code == code, error.code
        return
    raise AssertionError("ControlsError not raised")


async def check_round_trip_bool_choice_money(factory: ControlsRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    await repo.set_project(scope, "paid_models", True, locked=False, actor="admin", now=BASE_TIME)
    await repo.set_project(scope, "creativity", "a_little", locked=False, actor="admin", now=BASE_TIME)
    await repo.set_project(scope, "max_cost_per_question_usd", "0.000001", locked=False, actor="admin", now=BASE_TIME)
    await repo.set_user(scope, "actor-1", "always_cite", False, BASE_TIME)
    await repo.set_user(scope, "actor-1", "max_wait", "60", BASE_TIME)
    await repo.set_user(scope, "actor-1", "max_cost_per_question_usd", "0.000001", BASE_TIME)
    project = {row.control_id: row.value for row in await repo.project_values(scope)}
    assert project == {"paid_models": True, "creativity": "a_little", "max_cost_per_question_usd": "0.000001"}
    assert project["paid_models"] is True and project["max_cost_per_question_usd"] == "0.000001"
    user = {row.control_id: row.value for row in await repo.user_values(scope, "actor-1")}
    assert user == {"always_cite": False, "max_wait": "60", "max_cost_per_question_usd": "0.000001"}
    assert user["always_cite"] is False and type(user["max_cost_per_question_usd"]) is str
    ids = [row.control_id for row in await repo.project_values(scope)]
    assert ids == sorted(ids, key=CONTROL_IDS.index)


async def check_version_increments_and_lock_kept(factory: ControlsRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    first = await repo.set_project(scope, "web_fallback", True, locked=True, actor="admin", now=BASE_TIME)
    assert (first.version, first.locked, first.updated_by) == (1, True, "admin")
    later = BASE_TIME + timedelta(minutes=1)
    second = await repo.set_project(scope, "web_fallback", False, locked=False, actor="other", now=later)
    assert (second.version, second.locked, second.value) == (2, False, False)
    assert (second.updated_by, second.updated_at) == ("other", later)
    (stored,) = await repo.project_values(scope)
    assert stored == second
    third = await repo.set_project(scope, "web_fallback", False, locked=True, actor="admin", now=later)
    assert (third.version, third.locked) == (3, True)


async def check_scope_isolation(factory: ControlsRepoFactory) -> None:
    repo, scope, other = await factory(), make_scope(), make_scope()
    same_tenant = Scope(tenant_id=scope.tenant_id, project_id=make_scope().project_id)
    await repo.set_project(scope, "check_again", True, locked=False, actor="admin", now=BASE_TIME)
    await repo.set_user(scope, "actor-1", "reuse_answers", True, BASE_TIME)
    for foreign in (other, same_tenant):
        assert await repo.project_values(foreign) == ()
        assert await repo.user_values(foreign, "actor-1") == ()
        assert await repo.clear_project(foreign, "check_again") is False
        assert await repo.clear_user(foreign, "actor-1", "reuse_answers") is False
    assert len(await repo.project_values(scope)) == 1
    assert len(await repo.user_values(scope, "actor-1")) == 1


async def check_actor_isolation(factory: ControlsRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    await repo.set_user(scope, "actor-1", "reuse_answers", True, BASE_TIME)
    await repo.set_user(scope, "actor-2", "reuse_answers", False, BASE_TIME)
    (mine,) = await repo.user_values(scope, "actor-1")
    assert (mine.actor, mine.value) == ("actor-1", True)
    assert await repo.user_values(scope, "stranger") == ()
    assert await repo.clear_user(scope, "stranger", "reuse_answers") is False
    assert await repo.clear_user(scope, "actor-1", "reuse_answers") is True
    (theirs,) = await repo.user_values(scope, "actor-2")
    assert theirs.value is False


async def check_clear_returns_false_when_absent(factory: ControlsRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    assert await repo.clear_project(scope, "paid_models") is False
    assert await repo.clear_user(scope, "actor-1", "paid_models") is False
    await repo.set_project(scope, "paid_models", True, locked=False, actor="admin", now=BASE_TIME)
    await repo.set_user(scope, "actor-1", "paid_models", False, BASE_TIME)
    assert await repo.clear_project(scope, "paid_models") is True
    assert await repo.clear_project(scope, "paid_models") is False
    assert await repo.clear_user(scope, "actor-1", "paid_models") is True
    assert await repo.clear_user(scope, "actor-1", "paid_models") is False
    assert await repo.project_values(scope) == ()
    assert await repo.user_values(scope, "actor-1") == ()


async def check_invalid_writes_raise_without_writing(factory: ControlsRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    await _raises_controls(
        repo.set_project(scope, "paid_models", "yes", locked=False, actor="admin", now=BASE_TIME),
        "invalid_control_value",
    )
    await _raises_controls(
        repo.set_project(scope, "max_cost_per_question_usd", "11", locked=False, actor="admin", now=BASE_TIME),
        "invalid_control_value",
    )
    await _raises_controls(
        repo.set_project(scope, "nope", True, locked=False, actor="admin", now=BASE_TIME), "unknown_control"
    )
    await _raises_controls(repo.set_user(scope, "actor-1", "creativity", "wild", BASE_TIME), "invalid_control_value")
    await _raises_controls(repo.set_user(scope, "actor-1", "piece_size", "400", BASE_TIME), "not_user_overridable")
    await _raises_controls(
        repo.set_user(scope, "actor-1", "max_cost_per_month_usd", "5", BASE_TIME), "not_user_overridable"
    )
    await _raises_controls(
        repo.set_user(scope, "actor-1", "keep_file_text_in_logs", True, BASE_TIME), "not_user_overridable"
    )
    for bad_actor in ("", "a" * 129):
        try:
            await repo.set_user(scope, bad_actor, "paid_models", True, BASE_TIME)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid actor accepted")
    try:
        await repo.set_user(scope, "actor-1", "paid_models", True, datetime(2026, 1, 1))
    except ValueError:
        pass
    else:
        raise AssertionError("naive datetime accepted")
    assert await repo.project_values(scope) == ()
    assert await repo.user_values(scope, "actor-1") == ()


async def check_clear_unknown_control_raises(factory: ControlsRepoFactory) -> None:
    repo, scope = await factory(), make_scope()
    await _raises_controls(repo.clear_project(scope, "nope"), "unknown_control")
    await _raises_controls(repo.clear_user(scope, "actor-1", "nope"), "unknown_control")


CONTROLS_REPOSITORY_CHECKS = (
    check_round_trip_bool_choice_money,
    check_version_increments_and_lock_kept,
    check_scope_isolation,
    check_actor_isolation,
    check_clear_returns_false_when_absent,
    check_invalid_writes_raise_without_writing,
    check_clear_unknown_control_raises,
)
