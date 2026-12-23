import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from _templates import seeded_prompt_store
from fastapi.testclient import TestClient
from rag_foundry_answering.runner import LocalRunner
from rag_foundry_api.deps import get_run_service
from rag_foundry_api.main import create_app
from rag_foundry_contracts.usage import RunEstimateView
from rag_foundry_core.settings import Settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.indexing import IndexState
from rag_foundry_domain.runtime_settings import RuntimeSettings
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_providers.fake import fake_chat_profile, fake_embedding_profile

PROJECT = LOCAL_DEV_SCOPE.project_id
BASE = f"/api/v1/projects/{PROJECT}"
ESTIMATE, RUNS = f"{BASE}/runs:estimate", f"{BASE}/runs"
VERSION_ID = str(uuid.uuid4())


class CountingModel:
    """Model double: only a profile; any call is counted and fails the test."""

    def __init__(self, profile):
        self.profile, self.calls = profile, 0

    async def complete(self, request):
        self.calls += 1
        raise AssertionError("estimate must not call a model")

    async def embed(self, texts, *, input_type="document"):
        self.calls += 1
        raise AssertionError("estimate must not call a model")


class Index:
    def __init__(self, state=IndexState.READY):
        self.version = SimpleNamespace(id=VERSION_ID, state=state)

    async def get_index_version(self, scope, index_version_id):
        return self.version

    async def max_chunk_chars(self, scope, index_version_id):
        return 300


class Cap:
    def __init__(self, cap):
        self.cap = cap

    async def monthly_cap(self, scope):
        return self.cap


def _paid(profile, *, out_rate=Decimal(2)):
    caps = profile.capabilities.model_copy(update={"local": False})
    return profile.model_copy(
        update={"capabilities": caps, "cost_per_mtok_in": Decimal(1), "cost_per_mtok_out": out_rate}
    )


def _runner(*, chat_profile=None, index=None, **kwargs):
    chat, embed = CountingModel(chat_profile or fake_chat_profile()), CountingModel(fake_embedding_profile())

    def factory(_ledger, _budget, _retry, _tokens):
        return chat, embed

    uow = InMemoryUnitOfWorkFactory(indexes=index or Index(), prompts=seeded_prompt_store())
    runner = LocalRunner(uow, None, model_factory=factory, base=RuntimeSettings(), **kwargs)
    runner.test_uow, runner.models = uow, (chat, embed)
    return runner


def _client(runner=None):
    app = create_app(Settings(environment="test", auth_mode="dev"))
    if runner is not None:
        app.dependency_overrides[get_run_service] = lambda: runner
    return TestClient(app)


def _estimate(client, url=ESTIMATE, **extra):
    body = {"question": "Q", "technique_id": "R01"}
    body.update(extra)
    return client.post(url, json=body)


def _r02(**extra):
    return {"technique_id": "R02", "index_version_id": VERSION_ID, **extra}


def _no_side_effects(runner):
    assert [m.calls for m in runner.models] == [0, 0]
    assert runner.test_uow.committed == 0 and runner.test_uow.run_usage._rows == {}


def test_local_r02_estimate_is_all_zero():
    runner = _runner()
    response = _estimate(_client(runner), **_r02())
    assert response.status_code == 200
    data = response.json()
    assert [s["step"] for s in data["steps"]] == [
        "understanding",
        "retrieving",
        "picking",
        "generating",
        "checking_citations",
    ]
    assert all(s["max_usd"] == "0" for s in data["steps"])
    assert data["total_max_usd"] == "0" and data["paid_steps"] == 0
    assert data["blocked_by_cap"] is False and data["monthly_cap_usd"] is None
    RunEstimateView.model_validate(data)
    _no_side_effects(runner)


def test_configured_cap_is_shown_for_local_run_and_not_blocking():
    data = _estimate(_client(_runner(cap_source=Cap(Decimal("12.5"))))).json()
    assert data["monthly_cap_usd"] == "12.5" and data["blocked_by_cap"] is False


def test_paid_profile_bounds_are_decimal_strings_and_sum():
    runner = _runner(chat_profile=_paid(fake_chat_profile()))
    response = _estimate(_client(runner))
    data = response.json()
    expected = _run_estimate(runner)
    generating = next(s for s in data["steps"] if s["step"] == "generating")
    assert isinstance(generating["max_usd"], str) and Decimal(generating["max_usd"]) > 0
    assert Decimal(generating["max_usd"]) == next(s for s in expected.steps if s.step == "generating").max_usd
    assert Decimal(data["total_max_usd"]) == sum(Decimal(s["max_usd"]) for s in data["steps"])
    assert data["paid_steps"] == 1
    for value in (*(s["max_usd"] for s in data["steps"]), data["total_max_usd"]):
        assert isinstance(value, str)
    _no_side_effects(runner)


def _allow_paid(runner):
    import asyncio
    import sys
    from datetime import UTC, datetime

    from rag_foundry_domain import LOCAL_DEV_SCOPE as scope

    now = datetime(2026, 12, 1, tzinfo=UTC)
    controls = runner.test_uow.controls
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as loop:
        loop.run(controls.set_project(scope, "paid_models", True, locked=False, actor="admin", now=now))
        loop.run(controls.set_project(scope, "max_cost_per_question_usd", "10", locked=False, actor="admin", now=now))


def _run_estimate(runner):
    import asyncio
    import sys

    from rag_foundry_contracts.runs import RunRequest
    from rag_foundry_domain import LOCAL_DEV_SCOPE as scope

    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as loop:
        return loop.run(runner.estimate(scope, RunRequest(question="Q", technique_id="R01"))).estimate


def test_paid_profile_without_output_rate_is_null():
    runner = _runner(chat_profile=_paid(fake_chat_profile(), out_rate=None))
    data = _estimate(_client(runner)).json()
    generating = next(s for s in data["steps"] if s["step"] == "generating")
    assert generating["max_usd"] is None and data["total_max_usd"] is None


def test_cap_below_bound_is_blocked_but_200():
    runner = _runner(chat_profile=_paid(fake_chat_profile()), cap_source=Cap(Decimal("0.000001")))
    _allow_paid(runner)
    response = _estimate(_client(runner))
    assert response.status_code == 200
    data = response.json()
    assert data["blocked_by_cap"] is True and Decimal(data["monthly_cap_usd"]) == Decimal("0.000001")
    _no_side_effects(runner)


def test_out_of_scope_project_is_404():
    response = _estimate(_client(_runner()), url=f"/api/v1/projects/{uuid.uuid4()}/runs:estimate")
    assert response.status_code == 404


def test_missing_storage_is_503():
    response = _estimate(_client())
    assert response.status_code == 503 and response.json()["error"]["code"] == "storage_unavailable"


def test_index_version_required_matches_runs():
    client = _client(_runner())
    for url in (ESTIMATE, RUNS):
        response = _estimate(client, url=url, technique_id="R02")
        assert response.status_code == 422 and response.json()["error"]["code"] == "index_version_required"


def test_not_ready_matches_runs():
    client = _client(_runner(index=Index(IndexState.FAILED)))
    for url in (ESTIMATE, RUNS):
        response = _estimate(client, url=url, **_r02())
        assert response.status_code == 409 and response.json()["error"]["code"] == "not_ready"


def test_runs_route_still_runs_after_estimate_route_added():
    from rag_foundry_contracts.runs import RunResponse

    class Stub:
        scopes = []

        async def run(self, scope, body, *, actor=None):
            self.scopes.append(scope)
            return RunResponse(
                run_id=str(uuid.uuid4()),
                status="ungrounded",
                abstention_reason=None,
                answer="an answer",
                citations=(),
                evidence=(),
                pins={
                    "technique_id": "R01",
                    "technique_version": "1.0.0",
                    "index_version_id": None,
                    "embedding_key": None,
                    "chat_profile_id": "local-chat",
                    "chat_provider": "ollama",
                    "chat_model": "gemma4:e4b",
                    "prompt_template": "ungrounded-v1",
                    "min_score": None,
                    "k": None,
                },
                usage={"model_calls": 1, "input_tokens": 1, "output_tokens": 1, "estimated_cost_usd": "0"},
                warnings=(),
            )

    runner = Stub()
    response = _estimate(_client(runner), url=RUNS)
    assert response.status_code == 200 and response.json()["status"] == "ungrounded"
    assert runner.scopes == [LOCAL_DEV_SCOPE]


@pytest.mark.parametrize("path", ["runs:estimate", "runs", "runs:stream"])
def test_routes_are_distinct(path):
    app = create_app(Settings(environment="test", auth_mode="dev"))
    paths = {route.path for route in app.routes}
    assert f"/api/v1/projects/{{project_id}}/{path}" in paths
