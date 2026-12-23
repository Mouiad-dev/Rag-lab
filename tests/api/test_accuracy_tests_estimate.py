from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from rag_foundry_api.accuracy import estimate_test_run, estimate_test_run_route, list_test_sets
from rag_foundry_contracts.accuracy import TestRunRequest
from rag_foundry_domain.errors import NotFoundError
from rag_foundry_domain.indexing import IndexState
from rag_foundry_evaluation.dataset import EvalDataset, dump_dataset
from rag_foundry_evaluation.test_sets import TestSetStore
from rag_foundry_providers.adapters.ollama import ollama_embedding_profile
from starlette.exceptions import HTTPException
from starlette.requests import Request


def _dataset() -> EvalDataset:
    return EvalDataset.model_validate(
        {
            "format": "rag-foundry.eval-dataset",
            "format_version": "1",
            "dataset_id": "set-a",
            "dataset_version": "1",
            "description": "fixture",
            "documents": [{"doc_key": "doc-a", "text_sha256": "0" * 64, "length": 4}],
            "cases": [
                {
                    "case_id": "dev-a",
                    "question": "question text",
                    "language": "en",
                    "split": "dev",
                    "answerable": False,
                    "relevant": [],
                },
                {
                    "case_id": "validation-a",
                    "question": "another question",
                    "language": "en",
                    "split": "validation",
                    "answerable": False,
                    "relevant": [],
                },
                {
                    "case_id": "held-a",
                    "question": "held out question",
                    "language": "en",
                    "split": "held_out",
                    "answerable": False,
                    "relevant": [],
                },
            ],
        }
    )


def _profile(*, local: bool, rate: str = "10"):
    base = ollama_embedding_profile()
    return base.model_copy(
        update={
            "capabilities": base.capabilities.model_copy(update={"local": local}),
            "cost_per_mtok_in": Decimal("0") if local else Decimal(rate),
        }
    )


@pytest.mark.parametrize("technique", ["R02", "R03", "R06"])
def test_local_estimates_are_zero_and_include_only_dev_validation(technique: str) -> None:
    result = estimate_test_run(
        _dataset(),
        technique_id=technique,
        embedding_profile=_profile(local=True),
        paid_calls_on=False,
        monthly_cap_usd=Decimal("0"),
        cap_spent_usd=Decimal("0"),
    )
    assert result.total_max_usd == "0"
    assert result.local is True
    assert result.blocked_reason is None
    assert result.n_questions == 2
    assert isinstance(result.total_max_usd, str)


@pytest.mark.parametrize("technique", ["R02", "R03", "R06"])
def test_paid_calls_off_is_first_nonlocal_gate(technique: str) -> None:
    result = estimate_test_run(
        _dataset(),
        technique_id=technique,
        embedding_profile=_profile(local=False),
        paid_calls_on=False,
        monthly_cap_usd=None,
        cap_spent_usd=Decimal("0"),
    )
    assert result.blocked_reason == "paid_calls_off"
    if technique == "R03":
        assert result.total_max_usd == "0"


def test_monthly_cap_and_local_only_gates() -> None:
    profile = _profile(local=False)
    expensive = estimate_test_run(
        _dataset(),
        technique_id="R02",
        embedding_profile=profile,
        paid_calls_on=True,
        monthly_cap_usd=Decimal("0.00001"),
        cap_spent_usd=Decimal("0"),
    )
    assert expensive.blocked_reason == "monthly_cap_reached"
    allowed_cap = estimate_test_run(
        _dataset(),
        technique_id="R02",
        embedding_profile=profile,
        paid_calls_on=True,
        monthly_cap_usd=Decimal("5"),
        cap_spent_usd=Decimal("0"),
    )
    assert allowed_cap.blocked_reason == "test_runs_local_only"
    lexical = estimate_test_run(
        _dataset(),
        technique_id="R03",
        embedding_profile=profile,
        paid_calls_on=True,
        monthly_cap_usd=None,
        cap_spent_usd=Decimal("0"),
    )
    assert lexical.total_max_usd == "0"
    assert lexical.blocked_reason == "test_runs_local_only"
    assert all(isinstance(value, str) for value in (expensive.total_max_usd, allowed_cap.total_max_usd))


@pytest.mark.parametrize("technique", ["R02", "R03", "R06"])
def test_local_profile_ignores_monthly_cap(technique: str) -> None:
    result = estimate_test_run(
        _dataset(),
        technique_id=technique,
        embedding_profile=_profile(local=True),
        paid_calls_on=False,
        monthly_cap_usd=Decimal("1"),
        cap_spent_usd=Decimal("5"),
    )
    assert result.blocked_reason is None


def test_cost_unbounded_precedes_monthly_cap() -> None:
    profile = _profile(local=False).model_copy(update={"cost_per_mtok_in": None})
    result = estimate_test_run(
        _dataset(),
        technique_id="R02",
        embedding_profile=profile,
        paid_calls_on=True,
        monthly_cap_usd=Decimal("0"),
        cap_spent_usd=Decimal("100"),
    )
    assert result.total_max_usd is None
    assert result.blocked_reason == "cost_unbounded"


def _request(root: Path, profile=None) -> Request:
    app = FastAPI()
    app.state.test_set_store = TestSetStore(root)
    app.state.test_run_embedding_profile = profile or _profile(local=True)
    return Request({"type": "http", "app": app, "method": "GET", "path": "/", "headers": []})


def _control(control_id: str, value):
    return SimpleNamespace(control_id=control_id, value=value, locked=False)


class _Unit:
    """Fake unit of work. Index ids are owned by one project each; other lookups are not found."""

    def __init__(
        self,
        scope,
        profile_id: str,
        *,
        index_calls: list[str] | None = None,
        state: IndexState = IndexState.READY,
        index_profile_id: str | None = None,
        project_controls: tuple = (),
        spent: Decimal = Decimal("0"),
    ) -> None:
        self.scope = scope
        self.profile_id = index_profile_id or profile_id
        self.state = state
        self.index_calls = index_calls if index_calls is not None else []
        self.project_controls = project_controls
        self.spent = spent
        self.cap_spent_calls = 0
        self.owned = {"project-a": {"index-a"}, "project-b": {"index-b"}}
        self.indexes = self
        self.controls = self
        self.run_usage = self

    async def get_index_version(self, scope, index_version_id):
        self.index_calls.append(index_version_id)
        if index_version_id not in self.owned.get(scope.project_id, set()):
            raise NotFoundError()
        return SimpleNamespace(state=self.state, embedding_profile_id=self.profile_id)

    async def project_values(self, scope):
        return self.project_controls

    async def user_values(self, scope, actor):
        assert actor == "user-a"
        return ()

    async def cap_spent(self, scope, *, since):
        self.cap_spent_calls += 1
        return self.spent


def _factory(unit: _Unit):
    @asynccontextmanager
    async def open_uow(*, read_only=False):
        yield unit

    return open_uow


class _FakeEmbeddingProvider:
    def __init__(self, profile) -> None:
        self.profile = profile
        self.model_calls = 0

    async def embed(self, *_args, **_kwargs):
        self.model_calls += 1
        raise AssertionError("estimate must not call the embedding provider")


def _write_dataset(root: Path, *, project: str = "project-a", dataset=None) -> None:
    path = root / "tenant-a" / project / "set.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_dataset(dataset or _dataset()), encoding="utf-8")


def _auth(projects=("project-a",), roles=("admin",)):
    def scope_for(project_id):
        if project_id not in projects:
            raise HTTPException(404, detail={"code": "not_found"})
        return SimpleNamespace(tenant_id="tenant-a", project_id=project_id)

    return SimpleNamespace(scope_for=scope_for, roles=roles, actor_id="user-a")


def test_member_can_list_but_gets_403_on_estimate(tmp_path: Path) -> None:
    _write_dataset(tmp_path)
    request = _request(tmp_path)
    auth = _auth(roles=("member",))
    listed = asyncio.run(list_test_sets("project-a", request, auth))
    assert [item.dataset_id for item in listed] == ["set-a"]
    profile = request.app.state.test_run_embedding_profile
    unit = _Unit(None, profile.id)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            estimate_test_run_route(
                "project-a",
                TestRunRequest(dataset_id="set-a", index_version_id="index-a"),
                request,
                auth,
                _factory(unit),
            )
        )
    assert error.value.status_code == 403
    assert error.value.detail["code"] == "forbidden"
    assert unit.index_calls == []


def test_project_b_dataset_and_index_are_hidden_from_project_a(tmp_path: Path) -> None:
    _write_dataset(tmp_path, project="project-b", dataset=_dataset())
    request = _request(tmp_path)
    unit = _Unit(None, request.app.state.test_run_embedding_profile.id)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            estimate_test_run_route(
                "project-a",
                TestRunRequest(dataset_id="set-a", index_version_id="index-b"),
                request,
                _auth(),
                _factory(unit),
            )
        )
    assert error.value.status_code == 404
    assert error.value.detail["code"] == "test_set_not_found"
    assert unit.index_calls == []


def test_admin_estimate_is_scoped_and_makes_no_model_call(tmp_path: Path) -> None:
    _write_dataset(tmp_path)
    fake_provider = _FakeEmbeddingProvider(_profile(local=True))
    request = _request(tmp_path, fake_provider.profile)
    unit = _Unit(None, fake_provider.profile.id)
    result = asyncio.run(
        estimate_test_run_route(
            "project-a",
            TestRunRequest(dataset_id="set-a", index_version_id="index-a"),
            request,
            _auth(),
            _factory(unit),
        )
    )
    assert result.index_version_id == "index-a"
    assert result.blocked_reason is None
    assert result.total_max_usd == "0"
    assert unit.index_calls == ["index-a"]
    assert fake_provider.model_calls == 0


def _estimate(tmp_path: Path, index_id: str = "index-a", *, profile=None, **unit_kwargs):
    _write_dataset(tmp_path)
    request = _request(tmp_path, profile)
    unit = _Unit(None, request.app.state.test_run_embedding_profile.id, **unit_kwargs)
    result = asyncio.run(
        estimate_test_run_route(
            "project-a",
            TestRunRequest(dataset_id="set-a", index_version_id=index_id),
            request,
            _auth(),
            _factory(unit),
        )
    )
    return result, unit


def _error(tmp_path: Path, index_id: str = "index-a", **unit_kwargs) -> HTTPException:
    with pytest.raises(HTTPException) as error:
        _estimate(tmp_path, index_id, **unit_kwargs)
    return error.value


def test_other_project_index_returns_404_not_found(tmp_path: Path) -> None:
    error = _error(tmp_path, "index-b")
    assert error.status_code == 404
    assert error.detail["code"] == "not_found"


def test_index_not_ready_returns_409(tmp_path: Path) -> None:
    error = _error(tmp_path, state=IndexState.BUILDING)
    assert error.status_code == 409
    assert error.detail["code"] == "not_ready"


def test_embedding_profile_mismatch_returns_409(tmp_path: Path) -> None:
    error = _error(tmp_path, index_profile_id="some-other-profile")
    assert error.status_code == 409
    assert error.detail["code"] == "embedding_profile_mismatch"


@pytest.mark.parametrize("search_by,technique", [("words", "R03"), ("both", "R06")])
def test_search_by_maps_to_technique(tmp_path: Path, search_by: str, technique: str) -> None:
    result, _ = _estimate(tmp_path, project_controls=(_control("search_by", search_by),))
    assert result.technique_id == technique


def test_nonlocal_profile_with_paid_on_and_cap_above_bound_is_local_only(tmp_path: Path) -> None:
    result, unit = _estimate(
        tmp_path,
        profile=_profile(local=False),
        project_controls=(_control("paid_models", True), _control("max_cost_per_month_usd", "5")),
    )
    assert result.blocked_reason == "test_runs_local_only"
    assert unit.cap_spent_calls == 1


def test_local_profile_with_cap_below_spent_is_not_blocked_and_skips_usage_query(tmp_path: Path) -> None:
    result, unit = _estimate(
        tmp_path,
        project_controls=(_control("max_cost_per_month_usd", "1"),),
        spent=Decimal("5"),
    )
    assert result.blocked_reason is None
    assert unit.cap_spent_calls == 0


def test_out_of_scope_project_returns_404(tmp_path: Path) -> None:
    with pytest.raises(HTTPException) as error:
        asyncio.run(list_test_sets("project-b", _request(tmp_path), _auth()))
    assert error.value.status_code == 404
