import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from rag_foundry_domain.controls_service import ControlsMonthlyCap, ControlsService
from rag_foundry_domain.controls_testing import InMemoryControlsRepository
from rag_foundry_domain.errors import ControlsError
from rag_foundry_domain.run_usage import MonthlyCapSource
from rag_foundry_domain.runtime_settings import AnswerSettings, IndexingSettings, RunSettings, RunSnapshot
from rag_foundry_domain.testing import make_scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

NOW = datetime(2026, 3, 1, tzinfo=UTC)
INDEXING = IndexingSettings(c05_chunk_size=800, c05_chunk_overlap=60)


def make():
    repo = InMemoryControlsRepository()
    factory = InMemoryUnitOfWorkFactory(controls=repo)
    return ControlsService(factory), ControlsMonthlyCap(factory), repo, make_scope()


async def put(svc, scope, control_id, value, *, admin, target, locked=None, actor="u1"):
    return await svc.set(
        scope, actor=actor, is_admin=admin, control_id=control_id, target=target, value=value, locked=locked,
        now=NOW, indexing=INDEXING,
    )  # fmt: skip


def state(states, control_id):
    return next(s for s in states if s.control_id == control_id)


async def raises(coro, code):
    with pytest.raises(ControlsError) as info:
        await coro
    assert info.value.code == code


def test_member_cannot_write_project_or_lock():
    async def go():
        svc, _, repo, scope = make()
        await raises(put(svc, scope, "paid_models", True, admin=False, target="project"), "forbidden")
        await raises(put(svc, scope, "paid_models", True, admin=False, target="me", locked=True), "forbidden")
        assert await repo.project_values(scope) == ()
        assert await repo.user_values(scope, "u1") == ()

    asyncio.run(go())


def test_lock_blocks_member_and_project_value_wins():
    async def go():
        svc, _, repo, scope = make()
        await put(svc, scope, "web_fallback", False, admin=True, target="project", actor="adm")
        states, _ = await put(svc, scope, "web_fallback", True, admin=False, target="me")
        assert state(states, "web_fallback").value is True and state(states, "web_fallback").source == "user"
        states, _ = await put(svc, scope, "web_fallback", False, admin=True, target="project", locked=True, actor="adm")
        assert state(states, "web_fallback").value is False and state(states, "web_fallback").locked
        assert len(await repo.user_values(scope, "u1")) == 1

    asyncio.run(go())


def test_locked_control_rejects_member_write_without_writing():
    async def go():
        svc, _, repo, scope = make()
        await put(svc, scope, "paid_models", True, admin=True, target="project", locked=True, actor="adm")
        await raises(put(svc, scope, "paid_models", False, admin=False, target="me"), "control_locked")
        assert await repo.user_values(scope, "u1") == ()
        await raises(
            svc.clear(scope, actor="u1", is_admin=False, control_id="paid_models", target="me", indexing=INDEXING),
            "control_locked",
        )

    asyncio.run(go())


def test_user_wins_until_lock_then_project_wins_and_user_row_stays():
    async def go():
        svc, _, repo, scope = make()
        await put(svc, scope, "always_cite", True, admin=True, target="project", actor="adm")
        states, _ = await put(svc, scope, "always_cite", False, admin=False, target="me")
        assert state(states, "always_cite").value is False
        states, _ = await put(svc, scope, "always_cite", True, admin=True, target="project", locked=True, actor="adm")
        assert state(states, "always_cite").user_value is None  # that view is the admin's
        states = await svc.view(scope, actor="u1", is_admin=False, snapshot=None, indexing=INDEXING)
        row = state(states, "always_cite")
        assert row.value is True and row.source == "project" and row.user_value is False and not row.can_change
        assert len(await repo.user_values(scope, "u1")) == 1

    asyncio.run(go())


def test_lock_without_value_stores_effective_value():
    async def go():
        svc, _, repo, scope = make()
        states, _ = await put(svc, scope, "always_cite", None, admin=True, target="project", locked=True, actor="adm")
        row = state(states, "always_cite")
        assert row.locked and row.project_value is True
        (stored,) = await repo.project_values(scope)
        assert stored.value is True and stored.locked
        await raises(put(svc, scope, "always_cite", None, admin=False, target="me"), "invalid_control_value")

    asyncio.run(go())


def test_month_cap_is_project_only():
    async def go():
        svc, _, repo, scope = make()
        await raises(put(svc, scope, "max_cost_per_month_usd", "5", admin=False, target="me"), "not_user_overridable")
        await raises(put(svc, scope, "piece_size", "400", admin=False, target="me"), "not_user_overridable")
        assert await repo.user_values(scope, "u1") == ()

    asyncio.run(go())


def test_question_cap_member_limit():
    async def go():
        svc, _, repo, scope = make()
        key = "max_cost_per_question_usd"
        await raises(put(svc, scope, key, "1", admin=False, target="me"), "above_project_limit")  # default 0
        await put(svc, scope, key, "2", admin=True, target="project", actor="adm")
        await raises(put(svc, scope, key, "2.5", admin=False, target="me"), "above_project_limit")
        states, _ = await put(svc, scope, key, "1.5", admin=False, target="me")
        assert state(states, key).value == "1.5" and state(states, key).source == "user"
        assert len(await repo.user_values(scope, "u1")) == 1

    asyncio.run(go())


def test_chunk_pair_checked_on_every_project_write():
    async def go():
        svc, _, repo, scope = make()
        await raises(
            put(svc, scope, "piece_size", "200", admin=True, target="project", actor="adm"), "overlap_too_large"
        )
        await raises(
            put(svc, scope, "piece_size", "200", admin=True, target="project", locked=True, actor="adm"),
            "overlap_too_large",
        )
        assert await repo.project_values(scope) == ()
        _, reindex = await put(svc, scope, "piece_size", "400", admin=True, target="project", actor="adm")
        assert reindex is True
        _, reindex = await put(svc, scope, "piece_size", "400", admin=True, target="project", actor="adm")
        assert reindex is False
        await raises(
            put(svc, scope, "piece_overlap", "120", admin=True, target="project", actor="adm"), "overlap_too_large"
        )
        _, reindex = await put(svc, scope, "piece_overlap", "0", admin=True, target="project", actor="adm")
        assert reindex is True
        _, reindex = await put(svc, scope, "piece_size", None, admin=True, target="project", locked=True, actor="adm")
        assert reindex is False

    asyncio.run(go())


def test_clear_rules():
    async def go():
        svc, _, repo, scope = make()
        await put(svc, scope, "check_again", True, admin=True, target="project", actor="adm")
        await raises(
            svc.clear(scope, actor="u1", is_admin=False, control_id="check_again", target="project", indexing=INDEXING),
            "forbidden",
        )
        states, _ = await svc.clear(
            scope, actor="adm", is_admin=True, control_id="check_again", target="project", indexing=INDEXING
        )
        assert state(states, "check_again").source == "default"
        await put(svc, scope, "piece_size", "400", admin=True, target="project", actor="adm")
        _, reindex = await svc.clear(
            scope, actor="adm", is_admin=True, control_id="piece_size", target="project", indexing=INDEXING
        )
        assert reindex is True
        await raises(
            svc.clear(scope, actor="u1", is_admin=False, control_id="piece_size", target="me", indexing=INDEXING),
            "not_user_overridable",
        )

    asyncio.run(go())


def test_other_scope_sees_defaults():
    async def go():
        svc, cap, _, scope = make()
        await put(svc, scope, "paid_models", True, admin=True, target="project", actor="adm")
        for other in (make_scope(), type(scope)(tenant_id=scope.tenant_id, project_id=make_scope().project_id)):
            states = await svc.view(other, actor="u1", is_admin=False, snapshot=None, indexing=INDEXING)
            assert state(states, "paid_models").value is False and state(states, "paid_models").source == "default"
            assert await cap.monthly_cap(other) == Decimal("0")

    asyncio.run(go())


def test_monthly_cap_source():
    async def go():
        svc, cap, _, scope = make()
        assert isinstance(cap, MonthlyCapSource)
        assert await cap.monthly_cap(scope) == Decimal("0")
        await put(svc, scope, "max_cost_per_month_usd", "12.5", admin=True, target="project", actor="adm")
        value = await cap.monthly_cap(scope)
        assert value == Decimal("12.5") and isinstance(value, Decimal)

    asyncio.run(go())


def test_runtime_value_for_unset_tuning_controls():
    async def go():
        svc, _, _, scope = make()
        snap = RunSnapshot(AnswerSettings(), RunSettings(deadline_s=90.0), {})
        states = await svc.view(scope, actor="u1", is_admin=False, snapshot=snap, indexing=INDEXING)
        assert state(states, "creativity").source == "unset"
        assert state(states, "creativity").runtime_value == snap.answer.temperature
        assert state(states, "max_wait").runtime_value == 90.0
        assert state(states, "piece_size").runtime_value == 800
        assert state(states, "piece_overlap").runtime_value == 60
        assert state(states, "paid_models").runtime_value is None
        assert state(states, "piece_size").can_change is False
        admin_states = await svc.view(scope, actor="a", is_admin=True, snapshot=snap, indexing=INDEXING)
        assert state(admin_states, "piece_size").can_change is True

    asyncio.run(go())


def test_unlock_without_project_row_writes_nothing():
    async def go():
        svc, _, repo, scope = make()
        states, _ = await put(svc, scope, "always_cite", None, admin=True, target="project", locked=False, actor="adm")
        assert await repo.project_values(scope) == ()
        assert state(states, "always_cite").source == "default"

    asyncio.run(go())
