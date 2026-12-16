"""`rag-foundry-usage purge`: retention window, exit codes and content-free output (ADR-0036 D8)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from rag_foundry_api.usage_cli import main as usage_main
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import StoreError
from rag_foundry_domain.run_usage_testing import InMemoryRunUsageRepository, make_new_run_usage
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

NOW = datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)
TENANT_A = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
TENANT_B = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))


def _run(coro):
    return asyncio.run(coro)


def _seed(repo: InMemoryRunUsageRepository, scope: Scope, run_id: str, age_days: int) -> None:
    _run(repo.record(scope, make_new_run_usage(run_id), NOW - timedelta(days=age_days)))


def _ids(repo: InMemoryRunUsageRepository, scope: Scope) -> set[str]:
    return {row.run_id for row in _run(repo.list_runs(scope))}


def _two_tenant_repo() -> InMemoryRunUsageRepository:
    repo = InMemoryRunUsageRepository()
    _seed(repo, TENANT_A, "a-399", 399)
    _seed(repo, TENANT_A, "a-401", 401)
    _seed(repo, TENANT_B, "b-399", 399)
    _seed(repo, TENANT_B, "b-401", 401)
    return repo


@pytest.fixture(autouse=True)
def _no_retention_env(monkeypatch):
    monkeypatch.delenv("RAG_FOUNDRY_USAGE_RETENTION_DAYS", raising=False)


def test_default_400_days_keeps_399_and_deletes_401_in_every_tenant(capsys):
    repo = _two_tenant_repo()
    factory = InMemoryUnitOfWorkFactory(run_usage=repo)
    assert usage_main(["purge"], factory=factory, now=NOW) == 0
    assert _ids(repo, TENANT_A) == {"a-399"}
    assert _ids(repo, TENANT_B) == {"b-399"}
    cutoff = NOW - timedelta(days=400)
    assert capsys.readouterr().out == f"deleted 2 usage runs older than {cutoff:%Y-%m-%d} UTC\n"


def test_default_comes_from_retention_setting(monkeypatch, capsys):
    monkeypatch.setenv("RAG_FOUNDRY_USAGE_RETENTION_DAYS", "100")
    repo = InMemoryRunUsageRepository()
    _seed(repo, TENANT_A, "keep-99", 99)
    _seed(repo, TENANT_A, "drop-101", 101)
    assert usage_main(["purge"], factory=InMemoryUnitOfWorkFactory(run_usage=repo), now=NOW) == 0
    assert _ids(repo, TENANT_A) == {"keep-99"}
    assert "deleted 1 usage runs" in capsys.readouterr().out


def test_days_30_deletes_older_than_30(capsys):
    repo = InMemoryRunUsageRepository()
    _seed(repo, TENANT_A, "keep-29", 29)
    _seed(repo, TENANT_A, "drop-31", 31)
    assert usage_main(["purge", "--days", "30"], factory=InMemoryUnitOfWorkFactory(run_usage=repo), now=NOW) == 0
    assert _ids(repo, TENANT_A) == {"keep-29"}
    assert "deleted 1 usage runs" in capsys.readouterr().out


def test_days_below_30_exits_2_and_deletes_nothing(capsys):
    repo = InMemoryRunUsageRepository()
    _seed(repo, TENANT_A, "old", 40)
    with pytest.raises(SystemExit) as excinfo:
        usage_main(["purge", "--days", "10"], factory=InMemoryUnitOfWorkFactory(run_usage=repo), now=NOW)
    assert excinfo.value.code == 2
    assert _ids(repo, TENANT_A) == {"old"}
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("days", ["3651", "0", "x"])
def test_bad_days_exit_2(days, capsys):
    repo = InMemoryRunUsageRepository()
    with pytest.raises(SystemExit) as excinfo:
        usage_main(["purge", "--days", days], factory=InMemoryUnitOfWorkFactory(run_usage=repo), now=NOW)
    assert excinfo.value.code == 2
    assert days not in capsys.readouterr().err


@pytest.mark.parametrize("value", [29, 3651])
def test_settings_reject_retention_outside_30_to_3650(value):
    with pytest.raises(ValidationError):
        Settings(environment="test", usage_retention_days=value)


def test_settings_accept_bounds():
    assert Settings(environment="test", usage_retention_days=30).usage_retention_days == 30
    assert Settings(environment="test", usage_retention_days=3650).usage_retention_days == 3650


class _FailingRepo(InMemoryRunUsageRepository):
    async def purge_before(self, cutoff: datetime) -> int:
        raise StoreError("store_unavailable")


def test_store_error_prints_code_only(capsys):
    factory = InMemoryUnitOfWorkFactory(run_usage=_FailingRepo())
    assert usage_main(["purge"], factory=factory, now=NOW) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "purge failed: store_unavailable\n"


class _DriverFailingRepo(InMemoryRunUsageRepository):
    async def purge_before(self, cutoff: datetime) -> int:
        raise RuntimeError("connection to secret-host failed for user admin")


def test_driver_error_prints_fixed_code_without_its_text(capsys):
    factory = InMemoryUnitOfWorkFactory(run_usage=_DriverFailingRepo())
    assert usage_main(["purge"], factory=factory, now=NOW) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "purge failed: store_error\n"
    assert "secret-host" not in err
