"""Readonly PostgreSQL analytics datasource (needs the optional `postgres` extra).

The DSN belongs to a dedicated login role that can only SELECT allowlisted views; row-level security on
tenant/project is the second wall behind the compiler. Per query: one connection, a READ ONLY transaction,
a transaction-local statement timeout and scope settings, then rollback. Errors carry a code only, never
the DSN, a password, SQL text or values.
"""

import math
from datetime import UTC, datetime

import psycopg
from psycopg import errors as pg_errors
from pydantic import SecretStr
from rag_foundry_domain.documents import Scope

from rag_foundry_tools.sql.catalog import SqlCatalog
from rag_foundry_tools.sql.compile import compile_query
from rag_foundry_tools.sql.errors import SqlToolError
from rag_foundry_tools.sql.query_spec import QuerySpec
from rag_foundry_tools.sql.sqlite_source import SqlResult


class PostgresReadonlySource:
    def __init__(
        self,
        dsn: SecretStr,
        catalog: SqlCatalog,
        timeout_ms: int = 2000,
        row_cap: int = 200,
        cell_chars: int = 500,
    ) -> None:
        if timeout_ms < 1 or row_cap < 1 or cell_chars < 1:
            raise ValueError("limits must be positive")
        self._dsn = dsn
        self._catalog = catalog
        self._timeout_ms = timeout_ms
        self._row_cap = row_cap
        self._cell_chars = cell_chars

    @property
    def row_cap(self) -> int:
        return self._row_cap

    def __repr__(self) -> str:
        return f"PostgresReadonlySource(datasource_id={self._catalog.datasource_id!r})"

    def _cut(self, value):
        if isinstance(value, str):
            return value[: self._cell_chars]
        if isinstance(value, (bytes, bytearray, memoryview)):
            return "[binary]"
        if isinstance(value, (dict, list, tuple)):  # json/jsonb and arrays: cap their text form like any other cell
            return str(value)[: self._cell_chars]
        return value

    async def _run(self, sql: str, params: dict, scope: Scope, fetch: int) -> tuple[list[str], list[tuple]]:
        # Errors are raised outside the `except` blocks so neither `__cause__` nor `__context__` keeps the driver
        # exception, whose text can name the host, user or SQL.
        code = None
        try:
            return await self._run_inner(sql, params, scope, fetch)
        except pg_errors.QueryCanceled:
            code = "sql_timeout"
        except (pg_errors.InsufficientPrivilege, pg_errors.ReadOnlySqlTransaction):
            code = "sql_denied"
        except psycopg.Error:
            code = "sql_unavailable"
        raise SqlToolError(code)

    async def _run_inner(self, sql: str, params: dict, scope: Scope, fetch: int) -> tuple[list[str], list[tuple]]:
        connect_timeout = max(1, math.ceil(self._timeout_ms / 1000))
        conn = await psycopg.AsyncConnection.connect(self._dsn.get_secret_value(), connect_timeout=connect_timeout)
        try:
            await conn.set_read_only(True)  # async connections: the first statement opens BEGIN READ ONLY
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT set_config('statement_timeout', %s, true),"
                    " set_config('app.tenant_id', %s, true), set_config('app.project_id', %s, true)",
                    (str(self._timeout_ms), scope.tenant_id, scope.project_id),
                )
                await cur.execute(sql, params)
                names = [d.name for d in cur.description or []]
                rows = await cur.fetchmany(fetch)
            return names, rows
        finally:
            try:
                await conn.rollback()
            except psycopg.Error:
                pass
            try:
                await conn.close()
            except psycopg.Error:
                pass

    async def query(self, spec: QuerySpec, scope: Scope) -> SqlResult:
        compiled = compile_query(spec, self._catalog, scope, self._row_cap, "postgresql")
        names, rows = await self._run(compiled.sql, compiled.params, scope, compiled.limit + 1)
        truncated = len(rows) > compiled.limit
        cleaned = [tuple(self._cut(v) for v in row) for row in rows[: compiled.limit]]
        return SqlResult(
            columns=tuple(names),
            rows=cleaned,
            truncated=truncated,
            row_count=len(cleaned),
            lineage={
                "datasource_id": self._catalog.datasource_id,
                "view": spec.view,
                "view_version": compiled.view_version,
                "spec_sha256": compiled.spec_sha256,
                "sql_sha256": compiled.sql_sha256,
                "as_of": datetime.now(UTC).isoformat(),
            },
        )
