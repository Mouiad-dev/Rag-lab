import asyncio
import sqlite3
import time

import pytest
from rag_foundry_tools.sql import SqliteReadonlySource, SqlToolError, parse_spec
from sql_support import CATALOG, RIYADH, SCOPE_A, SCOPE_B


def q(source, data, scope=SCOPE_A):
    return asyncio.run(source.query(parse_spec(data), scope))


def raw(source, sql, params=None):
    return asyncio.run(source._run_raw(sql, params))


def spec(**over):
    base = {"view": "v_sales", "select": ["region", "amount"], "limit": 50}
    base.update(over)
    return base


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM sales",
        "INSERT INTO sales (region) VALUES ('x')",
        "UPDATE sales SET amount = 0",
        "DROP TABLE sales",
        "ATTACH DATABASE ':memory:' AS other",
        "PRAGMA writable_schema=ON",
        "SELECT * FROM users",
        "SELECT * FROM sales",
        "SELECT * FROM sqlite_master",
        "SELECT load_extension('nothing')",
        "SELECT zeroblob(1000000000)",
        "SELECT lower(region) FROM v_sales",
        "SELECT * FROM v_sales JOIN users ON 1=1",
        "SELECT (SELECT password_hash FROM users) FROM v_sales",
    ],
)
def test_raw_statements_denied(source, db_path, sql):
    with pytest.raises(SqlToolError) as err:
        raw(source, sql)
    assert err.value.code == "sql_denied"
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT count(*) FROM sales").fetchone()[0] == 6
    conn.close()


def test_raw_view_read_is_allowed_only_via_catalogue_view(source):
    rows = raw(source, "SELECT region FROM v_sales")
    assert len(rows) == 6


def test_missing_database_is_unavailable(tmp_path):
    src = SqliteReadonlySource(tmp_path / "missing.db", CATALOG)
    with pytest.raises(SqlToolError) as err:
        q(src, spec())
    assert err.value.code == "sql_unavailable"
    assert str(tmp_path) not in str(err.value)


def test_tenant_isolation(source):
    res = q(source, spec(select=["region", "amount", "note"]))
    assert res.row_count == 4
    flat = str(res.rows)
    assert "B-SECRET" not in flat
    assert all(r[1] < 100 for r in res.rows)
    res_b = q(source, spec(select=["region", "amount"]), SCOPE_B)
    assert sorted(r[1] for r in res_b.rows) == [1000, 2000]


def test_project_scope_is_enforced_too(source):
    mixed = SCOPE_A.model_copy(update={"project_id": SCOPE_B.project_id})
    assert q(source, spec(), mixed).row_count == 0


def test_injection_string_stays_literal(source, db_path):
    res = q(source, spec(filters=[{"column": "region", "op": "=", "value": "'; DROP TABLE sales;--"}]))
    assert res.row_count == 0
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT count(*) FROM sales").fetchone()[0] == 6
    conn.close()


def test_arabic_filter_matches(source):
    res = q(source, spec(filters=[{"column": "region", "op": "=", "value": RIYADH}]))
    assert res.rows == [(RIYADH, 7)]


def test_prefix_wildcards_match_literally(source):
    res = q(source, spec(select=["note"], filters=[{"column": "note", "op": "prefix", "value": "100%"}]))
    assert res.rows == [("100% sure",)]
    res = q(source, spec(select=["note"], filters=[{"column": "note", "op": "prefix", "value": "a_"}]))
    assert res.rows == [("a_b",)]
    res = q(source, spec(select=["note"], filters=[{"column": "note", "op": "prefix", "value": "%"}]))
    assert res.row_count == 0


def test_in_between_date_and_aggregates(source):
    res = q(source, spec(filters=[{"column": "region", "op": "in", "value": ["north", "south"]}]))
    assert sorted(r[1] for r in res.rows) == [5, 10, 20]
    res = q(
        source,
        spec(
            select=["amount"], filters=[{"column": "sold_on", "op": "between", "value": ["2024-01-01", "2024-02-28"]}]
        ),
    )
    assert res.rows == [(10,), (20,)]
    res = q(
        source,
        spec(
            select=["region", {"agg": "sum", "column": "amount"}, {"agg": "count", "column": "*"}],
            group_by=["region"],
            order_by=[{"column": "sum_amount", "direction": "desc"}],
        ),
    )
    assert res.columns == ("region", "sum_amount", "count_all")
    assert res.rows[0] == ("north", 30, 2)
    res = q(source, spec(select=[{"agg": "avg", "column": "price"}]))
    assert res.rows == [(1.875,)]


def test_default_order_is_deterministic(source):
    a = q(source, spec())
    b = q(source, spec())
    assert a.rows == b.rows
    assert a.rows == sorted(a.rows)


def test_truncation_at_row_cap(db_path):
    src = SqliteReadonlySource(db_path, CATALOG, row_cap=3)
    res = q(src, spec(limit=200))
    assert res.truncated is True
    assert res.row_count == 3
    full = SqliteReadonlySource(db_path, CATALOG, row_cap=4)
    res = q(full, spec(limit=200))
    assert res.truncated is False
    assert res.row_count == 4


def test_user_limit_below_cap(source):
    res = q(source, spec(limit=2))
    assert res.row_count == 2
    assert res.truncated is True


def test_long_cells_are_cut(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE sales SET note = ? WHERE region = 'south'", ("n" * 900,))
    conn.commit()
    conn.close()
    src = SqliteReadonlySource(db_path, CATALOG, cell_chars=40)
    res = q(src, spec(select=["note"], filters=[{"column": "region", "op": "=", "value": "south"}]))
    assert res.rows == [("n" * 40,)]


def test_recursive_view_times_out(db_path):
    src = SqliteReadonlySource(db_path, CATALOG, timeout_s=0.4)
    started = time.monotonic()
    with pytest.raises(SqlToolError) as err:
        asyncio.run(
            src.query(
                parse_spec({"view": "v_loop", "select": ["x"]}),
                SCOPE_A,
            )
        )
    assert err.value.code == "sql_timeout"
    assert time.monotonic() - started < 0.8


def test_lineage(source):
    res = q(source, spec())
    lin = res.lineage
    assert lin["datasource_id"] == "demo"
    assert lin["view"] == "v_sales"
    assert lin["view_version"] == 3
    assert len(lin["spec_sha256"]) == 64
    assert len(lin["sql_sha256"]) == 64
    assert lin["as_of"]


def test_binary_cells_are_replaced_by_marker(db_path, source):
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE sales SET note = x'00ff' WHERE region = 'south'")
    conn.commit()
    conn.close()
    res = q(source, spec(select=["note"], filters=[{"column": "region", "op": "=", "value": "south"}]))
    assert res.rows == [("[binary]",)]


def test_readfile_is_not_executable(source):
    # readfile is not built into stdlib SQLite; either denial or "no such function" is acceptable.
    with pytest.raises(SqlToolError) as err:
        raw(source, "SELECT readfile('x')")
    assert err.value.code in {"sql_denied", "sql_unavailable"}
