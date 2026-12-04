"""Offline checks for the Postgres source (no database): unreachable host and cell capping."""

import asyncio

import pytest
from pydantic import SecretStr
from sql_support import CATALOG, SCOPE_A

pytest.importorskip("psycopg")

from rag_foundry_tools.sql.errors import SqlToolError  # noqa: E402
from rag_foundry_tools.sql.postgres_source import PostgresReadonlySource  # noqa: E402
from rag_foundry_tools.sql.query_spec import parse_spec  # noqa: E402


def test_unreachable_database_error_holds_no_chained_driver_error():
    secret = "pw-" + "q" * 20
    dsn = f"postgresql://someone:{secret}@127.0.0.1:1/db"
    src = PostgresReadonlySource(SecretStr(dsn), CATALOG, timeout_ms=1000)
    spec = parse_spec({"view": "v_sales", "select": ["region"]})
    with pytest.raises(SqlToolError) as err:
        asyncio.run(src.query(spec, SCOPE_A))
    assert err.value.code == "sql_unavailable"
    assert err.value.__cause__ is None and err.value.__context__ is None
    assert secret not in str(err.value) and secret not in repr(err.value) and secret not in repr(src)


def test_json_and_array_cells_are_capped():
    src = PostgresReadonlySource(SecretStr("postgresql://x@127.0.0.1:1/db"), CATALOG, cell_chars=10)
    assert src._cut({"k": "v" * 100}) == str({"k": "v" * 100})[:10]
    assert src._cut(["a" * 50]) == str(["a" * 50])[:10]
    assert src._cut(b"\x00") == "[binary]"
    assert src._cut(42) == 42
