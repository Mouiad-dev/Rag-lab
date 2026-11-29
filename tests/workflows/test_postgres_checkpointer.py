"""Offline behavior for the optional Postgres workflow checkpointer."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_workflows import postgres_checkpointer


def test_missing_postgres_extra_is_reported_as_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    import rag_foundry_workflows.runner as runner_module

    def missing_package(name: str) -> None:
        raise ModuleNotFoundError("optional package missing", name="psycopg")

    monkeypatch.setattr(runner_module.importlib, "import_module", missing_package)

    async def open_saver() -> None:
        async with postgres_checkpointer(SecretStr("postgresql+psycopg://user:pass@localhost/db")):
            pass

    with pytest.raises(WorkflowError) as info:
        asyncio.run(open_saver())
    assert info.value.code == "checkpointer_unavailable"


def test_connection_error_does_not_expose_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    import rag_foundry_workflows.runner as runner_module

    dsn = "postgresql+psycopg://user:secret-dsn-canary@localhost/db"

    class BrokenSaver:
        @staticmethod
        @asynccontextmanager
        async def from_conn_string(conn_string: str, *, serde):
            assert conn_string == dsn.replace("postgresql+psycopg://", "postgresql://", 1)
            raise RuntimeError(f"connection failed: {dsn}")
            yield

    monkeypatch.setattr(
        runner_module.importlib,
        "import_module",
        lambda _name: SimpleNamespace(AsyncPostgresSaver=BrokenSaver),
    )

    async def open_saver() -> None:
        async with postgres_checkpointer(SecretStr(dsn)):
            pass

    with pytest.raises(WorkflowError) as info:
        asyncio.run(open_saver())
    assert "checkpointer_unavailable" == info.value.code
    assert "secret-dsn-canary" not in str(info.value)
    assert "secret-dsn-canary" not in repr(info.value)
    # `from None` must hide the DSN-bearing driver error from reporters that walk the chain.
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


def test_unrelated_missing_module_is_not_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    import rag_foundry_workflows.runner as runner_module

    def missing_other(name: str) -> None:
        raise ModuleNotFoundError("unrelated module missing", name="orjson")

    monkeypatch.setattr(runner_module.importlib, "import_module", missing_other)

    async def open_saver() -> None:
        async with postgres_checkpointer(SecretStr("postgresql+psycopg://user:pass@localhost/db")):
            pass

    with pytest.raises(ModuleNotFoundError) as info:
        asyncio.run(open_saver())
    assert info.value.name == "orjson"
