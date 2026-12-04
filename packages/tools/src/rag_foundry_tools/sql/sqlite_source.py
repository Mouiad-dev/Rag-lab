"""Readonly SQLite datasource: ro URI, query_only, a deny-by-default authorizer and a deadline.

Defence in depth behind the compiler: even a hand-written statement cannot write, attach, call
functions outside the allowlist or read a base table except through its catalogue view.
"""

import asyncio
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from rag_foundry_domain.documents import Scope

from rag_foundry_tools.sql.catalog import SqlCatalog
from rag_foundry_tools.sql.compile import compile_query
from rag_foundry_tools.sql.errors import SqlToolError
from rag_foundry_tools.sql.query_spec import QuerySpec

_SQLITE_RECURSIVE = getattr(sqlite3, "SQLITE_RECURSIVE", 33)
_PROGRESS_STEPS = 1000
# LIKE ... ESCAPE is parsed by SQLite into a call of the internal like() function.
_INTERNAL_FUNCTIONS = frozenset({"like"})


@dataclass(frozen=True)
class SqlResult:
    columns: tuple[str, ...]
    rows: list[tuple]
    truncated: bool
    row_count: int
    lineage: dict


class SqliteReadonlySource:
    def __init__(
        self,
        path: Path | str,
        catalog: SqlCatalog,
        timeout_s: float = 2,
        row_cap: int = 200,
        cell_chars: int = 500,
    ) -> None:
        if timeout_s <= 0 or row_cap < 1 or cell_chars < 1:
            raise ValueError("limits must be positive")
        self._uri = Path(path).resolve().as_uri() + "?mode=ro"
        self._catalog = catalog
        self._timeout_s = timeout_s
        self._row_cap = row_cap
        self._cell_chars = cell_chars
        self._functions = frozenset(catalog.aggregates) | _INTERNAL_FUNCTIONS
        self._views = {v.name: frozenset(v.base_tables) for v in catalog.views}

    @property
    def row_cap(self) -> int:
        return self._row_cap

    def _authorizer(self, action, arg1, arg2, db_name, source) -> int:
        if action in (sqlite3.SQLITE_SELECT, _SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION:
            return sqlite3.SQLITE_OK if arg2 in self._functions else sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ and db_name == "main":
            if arg1 in self._views:
                return sqlite3.SQLITE_OK
            # a base table is readable only while expanding the catalogue view that owns it
            if source in self._views and arg1 in self._views[source]:
                return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def _connect(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(self._uri, uri=True, timeout=self._timeout_s)
            conn.execute("PRAGMA query_only=ON")
        except sqlite3.Error:
            raise SqlToolError("sql_unavailable") from None
        conn.set_authorizer(self._authorizer)
        return conn

    def _run(self, sql: str, params: dict, fetch: int) -> tuple[list[str], list[tuple]]:
        """Thread-bound worker: one connection per query."""
        conn = self._connect()
        deadline = time.monotonic() + self._timeout_s
        timed_out = False

        def progress() -> int:
            nonlocal timed_out
            if time.monotonic() > deadline:
                timed_out = True
                return 1
            return 0

        conn.set_progress_handler(progress, _PROGRESS_STEPS)
        try:
            cur = conn.execute(sql, params)
            names = [d[0] for d in cur.description or []]
            return names, cur.fetchmany(fetch)
        except sqlite3.Error as exc:
            if timed_out:
                raise SqlToolError("sql_timeout") from None
            if "not authorized" in str(exc) or "prohibited" in str(exc):
                raise SqlToolError("sql_denied") from None
            raise SqlToolError("sql_unavailable") from None
        finally:
            conn.close()

    async def _run_raw(self, sql: str, params: dict | None = None) -> list[tuple]:
        """Private: executes a statement that bypassed the compiler (defence-in-depth tests)."""
        _, rows = await asyncio.to_thread(self._run, sql, params or {}, self._row_cap + 1)
        return rows

    def _cut(self, value):
        if isinstance(value, str):
            return value[: self._cell_chars]
        if isinstance(value, bytes):
            return "[binary]"
        return value

    async def query(self, spec: QuerySpec, scope: Scope) -> SqlResult:
        compiled = compile_query(spec, self._catalog, scope, self._row_cap, "sqlite")
        names, rows = await asyncio.to_thread(self._run, compiled.sql, compiled.params, compiled.limit + 1)
        truncated = len(rows) > compiled.limit
        rows = rows[: compiled.limit]
        cleaned = [tuple(self._cut(v) for v in row) for row in rows]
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
