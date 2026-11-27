"""Compile a validated QuerySpec to parameterised SQL with SQLAlchemy Core (ADR-0026 D3).

Identifiers come only from the catalogue, values only as bound parameters (never inlined).
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Literal

from rag_foundry_domain.documents import Scope
from sqlalchemy import Date, Float, Integer, Text, bindparam, column, func, select, table
from sqlalchemy.dialects import sqlite

from rag_foundry_tools.sql.catalog import SqlCatalog
from rag_foundry_tools.sql.query_spec import AggSelect, QuerySpec, select_label, validate_spec

Dialect = Literal["sqlite", "postgresql"]
_TYPES = {"text": Text, "int": Integer, "real": Float, "date": Date}
_AGGS = {"count": func.count, "sum": func.sum, "avg": func.avg, "min": func.min, "max": func.max}


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    params: dict
    spec_sha256: str
    sql_sha256: str
    view_version: int
    dialect: str
    labels: tuple[str, ...]
    limit: int  # rows the caller may return; the SQL fetches limit + 1 to detect truncation


def spec_sha256(spec: QuerySpec) -> str:
    canonical = json.dumps(spec.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _dialect(name: Dialect):
    if name == "sqlite":
        return sqlite.dialect(paramstyle="named")
    if name == "postgresql":
        from sqlalchemy.dialects.postgresql import psycopg

        return psycopg.dialect()
    raise ValueError("unsupported dialect")


def compile_query(
    spec: QuerySpec, catalog: SqlCatalog, scope: Scope, row_cap: int, dialect: Dialect = "sqlite"
) -> CompiledQuery:
    view = validate_spec(spec, catalog)
    if row_cap < 1:
        raise ValueError("row_cap must be positive")
    tenant_col = column(view.tenant_column, Text)
    project_col = column(view.project_column, Text)
    cols = {name: column(name, _TYPES[kind]()) for name, kind in view.columns.items()}
    rel = table(view.name, tenant_col, project_col, *cols.values())

    outputs = []
    for item in spec.select:
        if isinstance(item, AggSelect):
            expr = _AGGS[item.agg]() if item.column == "*" else _AGGS[item.agg](cols[item.column])
            outputs.append(expr.label(select_label(item)))
        else:
            outputs.append(cols[item])

    n = 0
    conditions = [
        tenant_col == bindparam("scope_tenant", scope.tenant_id, type_=Text()),
        project_col == bindparam("scope_project", scope.project_id, type_=Text()),
    ]
    for flt in spec.filters:
        col = cols[flt.column]
        name = f"Pf{n}"
        n += 1
        if flt.op == "in":
            conditions.append(col.in_(bindparam(name, list(flt.value), expanding=True, type_=col.type)))
        elif flt.op == "between":
            lo, hi = flt.value
            conditions.append(
                col.between(bindparam(name + "a", lo, type_=col.type), bindparam(name + "b", hi, type_=col.type))
            )
        elif flt.op == "prefix":
            conditions.append(col.startswith(flt.value, autoescape=True))
        else:
            bound = bindparam(name, flt.value, type_=col.type)
            conditions.append(
                {
                    "=": col == bound,
                    "!=": col != bound,
                    "<": col < bound,
                    "<=": col <= bound,
                    ">": col > bound,
                    ">=": col >= bound,
                }[flt.op]
            )

    by_label = {select_label(item): out for item, out in zip(spec.select, outputs, strict=True)}
    if spec.order_by:
        order = [
            by_label[o.column].desc() if o.direction == "desc" else by_label[o.column].asc() for o in spec.order_by
        ]
    else:
        order = [out.asc() for out in outputs]

    limit = min(spec.limit, row_cap)
    stmt = select(*outputs).select_from(rel).where(*conditions)
    if spec.group_by:
        stmt = stmt.group_by(*[cols[g] for g in spec.group_by])
    stmt = stmt.order_by(*order).limit(limit + 1)

    compiled = stmt.compile(dialect=_dialect(dialect), compile_kwargs={"render_postcompile": True})
    sql = str(compiled)
    return CompiledQuery(
        sql=sql,
        params=dict(compiled.params),
        spec_sha256=spec_sha256(spec),
        sql_sha256=hashlib.sha256(sql.encode("utf-8")).hexdigest(),
        view_version=view.version,
        dialect=dialect,
        labels=tuple(by_label),
        limit=limit,
    )
