import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.container import AppContainer
from rag_foundry_api.deps import get_container, get_uow
from rag_foundry_api.main import create_app
from rag_foundry_api.usage import get_utc_now
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.run_usage import NewRunUsageStep
from rag_foundry_domain.run_usage_testing import InMemoryRunUsageRepository, make_new_run_usage
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
NOW = datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)


class FixedCap:
    async def monthly_cap(self, scope):
        return Decimal("10")


class Env:
    pass


def _build(request, roles=frozenset(), cap=None):
    env = Env()
    env.repo = InMemoryRunUsageRepository()
    env.uow = InMemoryUnitOfWorkFactory(run_usage=env.repo)
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id,), actor_id="actor-1", roles=roles
    )
    app.dependency_overrides[get_uow] = lambda: env.uow
    app.dependency_overrides[get_utc_now] = lambda: NOW
    if cap is not None:
        container = AppContainer(None, None, None, None, cap_source=cap)  # type: ignore[arg-type]
        app.dependency_overrides[get_container] = lambda: container
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


@pytest.fixture
def env(request):
    return _build(request)


@pytest.fixture
def admin(request):
    return _build(request, roles=frozenset({"admin"}))


def _url(suffix, scope=SCOPE):
    return f"/api/v1/projects/{scope.project_id}/usage{suffix}"


def _rec(env, run_id, when, scope=SCOPE, **kw):
    return asyncio.run(env.repo.record(scope, make_new_run_usage(run_id, **kw), when))


def test_daily_buckets_zero_filled_oldest_first(env):
    _rec(env, "a", datetime(2026, 3, 14, 23, 59, 59, tzinfo=UTC), cost_usd=Decimal("1"))
    _rec(env, "b", datetime(2026, 3, 15, 0, 0, 0, tzinfo=UTC), cost_usd=Decimal("2"))
    for days in (7, 30):
        body = env.client.get(_url("/summary"), params={"days": days}).json()
        assert len(body["daily"]) == days
        assert body["daily"][-1]["day"] == "2026-03-15" and body["daily"][0]["day"] < body["daily"][1]["day"]
        by_day = {d["day"]: d for d in body["daily"]}
        assert by_day["2026-03-14"]["cost_usd"] == "1" and by_day["2026-03-14"]["questions"] == 1
        assert by_day["2026-03-15"]["cost_usd"] == "2"
        assert by_day["2026-03-13"] == {"day": "2026-03-13", "cost_usd": "0", "questions": 0, "unknown_cost": 0}
    assert env.client.get(_url("/summary"), params={"days": 14}).status_code == 422


def test_today_month_unknown_and_percents(env):
    _rec(env, "a", datetime(2026, 3, 15, 1, tzinfo=UTC), cost_usd=Decimal("1"), estimated_max_usd=Decimal("4"))
    _rec(env, "b", datetime(2026, 3, 15, 2, tzinfo=UTC), cost_usd=Decimal("2"), estimated_max_usd=Decimal("4"))
    _rec(env, "c", datetime(2026, 3, 15, 3, tzinfo=UTC), cost_usd=None, estimated_max_usd=Decimal("4"))
    _rec(env, "old", datetime(2026, 3, 2, tzinfo=UTC), cost_usd=Decimal("5"))
    body = env.client.get(_url("/summary")).json()
    assert body["today"] == {"cost_usd": "3", "questions": 3, "unknown_cost": 1}
    assert body["month"]["cost_usd"] == "8" and body["month"]["questions"] == 4
    assert body["month"]["unknown_cost"] == 1
    assert body["per_question_usd"] == "1.5000000000"
    assert body["estimate_vs_real_percent"] == 38  # 3 / 8
    assert body["month"]["monthly_cap_usd"] is None and body["month"]["cap_percent"] is None


def test_money_fields_are_strings(env):
    _rec(env, "a", NOW, cost_usd=Decimal("0.000000123"))
    summary = env.client.get(_url("/summary")).json()
    listed = env.client.get(_url("/runs")).json()["items"][0]
    detail = env.client.get(_url("/runs/a")).json()
    assert isinstance(summary["today"]["cost_usd"], str) and isinstance(summary["per_question_usd"], str)
    assert isinstance(listed["cost_usd"], str) and isinstance(detail["estimated_max_usd"], str)


def test_cap_source_gives_cap_percent(request):
    env = _build(request, cap=FixedCap())
    _rec(env, "a", NOW, cost_usd=Decimal("12"))
    month = env.client.get(_url("/summary")).json()["month"]
    assert month["monthly_cap_usd"] == "10" and month["cap_spent_usd"] == "12" and month["cap_percent"] == 120


def test_member_sees_only_own_runs(env):
    _rec(env, "mine", NOW, actor="actor-1", cost_usd=Decimal("1"))
    _rec(env, "theirs", NOW, actor="actor-2", cost_usd=Decimal("2"))
    assert env.client.get(_url("/summary")).json()["today"]["cost_usd"] == "1"
    assert [i["run_id"] for i in env.client.get(_url("/runs")).json()["items"]] == ["mine"]
    assert env.client.get(_url("/runs/mine")).status_code == 200
    assert env.client.get(_url("/runs/theirs")).status_code == 404
    for suffix in ("/summary", "/runs"):
        denied = env.client.get(_url(suffix), params={"who": "all"})
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "forbidden"


def test_admin_who_all_sees_both_actors(admin):
    _rec(admin, "mine", NOW, actor="actor-1", cost_usd=Decimal("1"))
    _rec(admin, "theirs", NOW, actor="actor-2", cost_usd=Decimal("2"))
    assert admin.client.get(_url("/summary"), params={"who": "all"}).json()["today"]["cost_usd"] == "3"
    ids = {i["run_id"] for i in admin.client.get(_url("/runs"), params={"who": "all"}).json()["items"]}
    assert ids == {"mine", "theirs"}
    assert admin.client.get(_url("/runs/theirs")).status_code == 200


def test_out_of_scope_project_is_404(env):
    _rec(env, "a", NOW)
    for suffix in ("/summary", "/runs", "/runs/a"):
        assert env.client.get(_url(suffix, OTHER)).status_code == 404


def test_paging_returns_every_row_once(env):
    for i in range(5):
        _rec(env, f"r{i}", datetime(2026, 3, 15, i, tzinfo=UTC))
    seen, params = [], {"limit": 2}
    while True:
        page = env.client.get(_url("/runs"), params=params).json()
        seen += [i["run_id"] for i in page["items"]]
        if page["next_before"] is None:
            break
        params = {"limit": 2, "before": page["next_before"], "before_id": page["next_before_id"]}
    assert sorted(seen) == [f"r{i}" for i in range(5)] and len(seen) == 5
    lone = env.client.get(_url("/runs"), params={"before_id": "x"})
    assert lone.status_code == 422 and lone.json()["error"]["code"] == "invalid_cursor"
    assert env.client.get(_url("/runs"), params={"limit": 51}).status_code == 422


def test_over_estimate_shows_negative_saved_percent(env):
    new = make_new_run_usage("over", cost_usd=Decimal("5"), estimated_max_usd=Decimal("4"))
    asyncio.run(env.repo.record(SCOPE, new, NOW))
    assert env.client.get(_url("/runs/over")).json()["saved_percent"] == -25


def test_detail_steps_saved_percent_and_arabic_preview(env):
    step = NewRunUsageStep(
        step="generating", input_tokens=3, output_tokens=4, cached_tokens=0, model_profile_id="p", local=True
    )
    new = make_new_run_usage("a", cost_usd=Decimal("1"), estimated_max_usd=Decimal("4"), steps=(step,))
    new = new.model_copy(update={"question_preview": "\u0645\u0627 \u0647\u0648\u061f"})
    asyncio.run(env.repo.record(SCOPE, new, NOW))
    detail = env.client.get(_url("/runs/a")).json()
    assert detail["saved_percent"] == 75 and detail["question"] == "\u0645\u0627 \u0647\u0648\u061f"
    assert detail["steps"][0]["step"] == "generating" and detail["model_profile_id"] == "p"
