"""PostgreSQL readonly analytics source: separate login role, row-level security, read-only, timeout.

Needs a throwaway database (RAGF_TEST_DATABASE_URL, superuser). The schema and the readonly role are created
and dropped by the fixture only; no migration touches them.
"""

import asyncio
import os
import secrets
import sys
import time

import pytest
from pydantic import SecretStr
from rag_foundry_tools.sql import SqlCatalog, SqlToolError, ViewSpec, parse_spec
from sql_support import SCOPE_A, SCOPE_B

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    import psycopg
    from psycopg import errors as pg_errors
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from rag_foundry_tools.sql.postgres_source import PostgresReadonlySource

TIMEOUT_MS = 1000


def run(coro):
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        return runner.run(coro)


def _libpq_url() -> str:
    assert _URL
    return _URL.replace("postgresql+psycopg://", "postgresql://", 1)


def _catalog() -> SqlCatalog:
    def view(name, columns, version=1):
        return ViewSpec(
            name=name,
            version=version,
            description=name,
            columns=columns,
            tenant_column="tenant_id",
            project_column="project_id",
        )

    return SqlCatalog(
        datasource_id="analytics",
        aggregates=frozenset({"count", "sum"}),
        views=(
            view("v_sales", {"region": "text", "amount": "int"}),
            view("v_slow", {"x": "int"}),
            view("secrets_t", {"val": "text"}),
        ),
    )


@pytest.fixture(scope="module")
def env():
    suffix = secrets.token_hex(4)
    schema, role = f"analytics_{suffix}", f"rf_ro_{suffix}"
    password = "pw" + secrets.token_hex(12)
    S, R = sql.Identifier(schema), sql.Identifier(role)
    admin = psycopg.connect(_libpq_url(), autocommit=True)
    try:
        for stmt in (
            sql.SQL("CREATE SCHEMA {}").format(S),
            sql.SQL("CREATE TABLE {}.sales (tenant_id text, project_id text, region text, amount int)").format(S),
            sql.SQL("CREATE TABLE {}.secrets_t (tenant_id text, project_id text, val text)").format(S),
            sql.SQL(
                "CREATE VIEW {}.v_sales WITH (security_invoker=true, security_barrier=true) AS"
                " SELECT tenant_id, project_id, region, amount FROM {}.sales"
            ).format(S, S),
            sql.SQL(
                "CREATE VIEW {}.v_slow WITH (security_invoker=true, security_barrier=true) AS"
                " SELECT 1 AS x, s.tenant_id, s.project_id FROM {}.sales s, pg_sleep(10)"
            ).format(S, S),
            sql.SQL("ALTER TABLE {}.sales ENABLE ROW LEVEL SECURITY").format(S),
            sql.SQL("ALTER TABLE {}.sales FORCE ROW LEVEL SECURITY").format(S),
            sql.SQL(
                "CREATE POLICY scope ON {}.sales FOR SELECT USING ("
                "tenant_id = current_setting('app.tenant_id', true)"
                " AND project_id = current_setting('app.project_id', true))"
            ).format(S),
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(R, sql.Literal(password)),
            sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(R),
            sql.SQL("ALTER ROLE {} SET search_path = {}").format(R, S),
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(S, R),
            sql.SQL("GRANT SELECT ON {}.v_sales, {}.v_slow, {}.sales TO {}").format(S, S, S, R),
        ):
            admin.execute(stmt)
        for scope, rows in ((SCOPE_A, [("north", 10), ("south", 5)]), (SCOPE_B, [("east", 1000), ("west", 2000)])):
            for region, amount in rows:
                admin.execute(
                    sql.SQL("INSERT INTO {}.sales VALUES (%s, %s, %s, %s)").format(S),
                    (scope.tenant_id, scope.project_id, region, amount),
                )
        admin.execute(
            sql.SQL("INSERT INTO {}.secrets_t VALUES (%s, %s, 'SECRET-CANARY')").format(S),
            (SCOPE_A.tenant_id, SCOPE_A.project_id),
        )
        has_documents = admin.execute("SELECT to_regclass('public.documents') IS NOT NULL").fetchone()[0]
        dsn = make_conninfo(_libpq_url(), user=role, password=password)
        yield {"dsn": dsn, "password": password, "has_documents": has_documents}
    finally:
        try:
            admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(S))
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(R))
        finally:
            admin.close()


def _source(env, **kw) -> "PostgresReadonlySource":
    return PostgresReadonlySource(SecretStr(env["dsn"]), _catalog(), timeout_ms=kw.pop("timeout_ms", 2000), **kw)


def _q(source, data, scope=SCOPE_A):
    return run(source.query(parse_spec(data), scope))


def _role_conn(env):
    return psycopg.connect(env["dsn"], autocommit=True)


SALES = {"view": "v_sales", "select": ["region", "amount"]}


def test_tenant_a_sees_only_a_rows(env):
    result = _q(_source(env), SALES, SCOPE_A)
    assert sorted(result.rows) == [("north", 10), ("south", 5)]
    assert result.lineage["datasource_id"] == "analytics"


def test_tenant_b_sees_only_b_rows(env):
    result = _q(_source(env), SALES, SCOPE_B)
    assert sorted(result.rows) == [("east", 1000), ("west", 2000)]


def test_aggregate_through_source(env):
    result = _q(_source(env), {"view": "v_sales", "select": [{"agg": "sum", "column": "amount"}]}, SCOPE_B)
    assert result.rows == [(3000,)]


@pytest.mark.parametrize(
    "stmt",
    [
        "INSERT INTO sales VALUES ('x', 'y', 'r', 1)",
        "UPDATE sales SET amount = 0",
        "CREATE TABLE evil (a int)",
    ],
)
def test_raw_writes_denied_by_privileges(env, stmt):
    with _role_conn(env) as conn:
        conn.execute("SET default_transaction_read_only = off")  # so only privileges can block it
        with pytest.raises(pg_errors.InsufficientPrivilege):
            conn.execute(stmt)


def test_raw_insert_blocked_by_read_only_mode(env):
    with _role_conn(env) as conn:
        with pytest.raises(pg_errors.ReadOnlySqlTransaction):
            conn.execute("INSERT INTO sales VALUES ('x', 'y', 'r', 1)")


@pytest.mark.parametrize(
    "stmt",
    [
        "SELECT * FROM secrets_t",
        "SELECT * FROM pg_authid",
        "COPY (SELECT 1) TO PROGRAM 'echo pwned'",
    ],
)
def test_raw_reads_and_program_denied(env, stmt):
    with _role_conn(env) as conn:
        with pytest.raises(pg_errors.InsufficientPrivilege):
            conn.execute(stmt)


def test_raw_application_documents_table_denied(env):
    if not env["has_documents"]:
        print("skip reason: no public.documents table in this test database")
        pytest.skip("no public.documents table in this test database")
    with _role_conn(env) as conn:
        with pytest.raises(pg_errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM public.documents")


@pytest.mark.parametrize("relation", ["v_sales", "sales"])
def test_unset_tenant_setting_returns_no_rows(env, relation):
    with _role_conn(env) as conn:
        assert conn.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(relation))).fetchall() == []


def test_honest_limit_raw_sql_can_switch_tenant(env):
    """RLS on a session setting guards the compiled path only.

    With raw SQL the role can set `app.tenant_id` itself and read another tenant's rows. The model never
    gets raw SQL or the role's credentials; the compiler and this source are the only way it reaches Postgres.
    """
    with _role_conn(env) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, false)", (SCOPE_B.tenant_id,))
        conn.execute("SELECT set_config('app.project_id', %s, false)", (SCOPE_B.project_id,))
        rows = conn.execute("SELECT region FROM v_sales").fetchall()
    assert sorted(r[0] for r in rows) == ["east", "west"]


def test_slow_view_times_out(env):
    source = _source(env, timeout_ms=TIMEOUT_MS)
    started = time.perf_counter()
    with pytest.raises(SqlToolError) as err:
        _q(source, {"view": "v_slow", "select": ["x"]})
    assert err.value.code == "sql_timeout"
    assert time.perf_counter() - started < 2 * TIMEOUT_MS / 1000


def test_catalogue_view_without_privilege_is_denied(env):
    with pytest.raises(SqlToolError) as err:
        _q(_source(env), {"view": "secrets_t", "select": ["val"]})
    assert err.value.code == "sql_denied"


def test_no_dsn_or_password_in_errors(env):
    bad_password = make_conninfo(env["dsn"], password="wrong-" + env["password"])
    unreachable = make_conninfo(env["dsn"], host="127.0.0.1", port="1", hostaddr="127.0.0.1")
    cases = [
        (PostgresReadonlySource(SecretStr(bad_password), _catalog()), SALES, "sql_unavailable"),
        (PostgresReadonlySource(SecretStr(unreachable), _catalog()), SALES, "sql_unavailable"),
        (_source(env), {"view": "secrets_t", "select": ["val"]}, "sql_denied"),
        (_source(env, timeout_ms=TIMEOUT_MS), {"view": "v_slow", "select": ["x"]}, "sql_timeout"),
    ]
    for source, data, code in cases:
        with pytest.raises(SqlToolError) as err:
            _q(source, data)
        assert err.value.code == code
        text = str(err.value) + repr(err.value) + repr(source)
        for forbidden in (env["password"], env["dsn"], "SELECT", "SECRET-CANARY", "127.0.0.1"):
            assert forbidden not in text
        assert err.value.__cause__ is None
        assert err.value.__context__ is None  # the driver error (host, user, SQL) is not chained at all
