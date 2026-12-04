"""Typed QuerySpec the model fills instead of writing SQL, plus validation against the catalogue."""

import math
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StringConstraints, ValidationError

from rag_foundry_tools.sql.catalog import SqlCatalog, ViewSpec
from rag_foundry_tools.sql.errors import SqlToolError

_FROZEN = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
_INT_MIN, _INT_MAX = -(2**63), 2**63 - 1
MAX_STRING = 500
MAX_IN = 32

Name = Annotated[str, Field(max_length=64)]
StrValue = Annotated[str, StringConstraints(strict=True, max_length=MAX_STRING)]
Scalar = StrValue | StrictInt | StrictFloat
Op = Literal["=", "!=", "<", "<=", ">", ">=", "in", "between", "prefix"]


class AggSelect(BaseModel):
    model_config = _FROZEN
    agg: Annotated[str, Field(pattern=r"^[a-z_]{1,32}$")]
    column: Name


class Filter(BaseModel):
    model_config = _FROZEN
    column: Name
    op: Op
    value: Scalar | Annotated[list[Scalar], Field(min_length=1, max_length=MAX_IN)]


class OrderBy(BaseModel):
    model_config = _FROZEN
    column: Name
    direction: Literal["asc", "desc"] = "asc"


class QuerySpec(BaseModel):
    model_config = _FROZEN
    view: Name
    select: Annotated[list[Name | AggSelect], Field(min_length=1, max_length=8)]
    filters: Annotated[list[Filter], Field(max_length=8)] = []
    group_by: Annotated[list[Name], Field(max_length=3)] = []
    order_by: Annotated[list[OrderBy], Field(max_length=2)] = []
    limit: Annotated[int, Field(ge=1, le=200)] = 50


def parse_spec(data: object) -> QuerySpec:
    """Parse untrusted model output; any structural problem is a code-only error."""
    try:
        return QuerySpec.model_validate(data)
    except ValidationError:
        raise SqlToolError("sql_spec_invalid") from None


def select_label(item: str | AggSelect) -> str:
    if isinstance(item, str):
        return item
    return f"{item.agg}_all" if item.column == "*" else f"{item.agg}_{item.column}"


def _check_value(col_type: str, value: object) -> None:
    if isinstance(value, str):
        if len(value) > MAX_STRING:
            raise SqlToolError("sql_spec_invalid")
    elif isinstance(value, bool) or not isinstance(value, int | float):
        raise SqlToolError("sql_spec_invalid")
    elif isinstance(value, int):
        if not _INT_MIN <= value <= _INT_MAX:
            raise SqlToolError("sql_spec_invalid")
    elif not math.isfinite(value):
        raise SqlToolError("sql_spec_invalid")
    if col_type == "text":
        ok = isinstance(value, str)
    elif col_type == "int":
        ok = isinstance(value, int)
    elif col_type == "real":
        ok = isinstance(value, int | float)
    else:
        ok = isinstance(value, str)
        if ok:
            try:
                date.fromisoformat(value)
            except ValueError:
                ok = False
    if not ok:
        raise SqlToolError("sql_type_mismatch")


def _column_type(view: ViewSpec, name: str) -> str:
    if name in (view.tenant_column, view.project_column):
        raise SqlToolError("sql_scope_override")
    col_type = view.columns.get(name)
    if col_type is None:
        raise SqlToolError("sql_unknown_object")
    return col_type


def validate_spec(spec: QuerySpec, catalog: SqlCatalog) -> ViewSpec:
    """Check the spec against the catalogue; return the resolved view or raise a code-only error."""
    view = catalog.view(spec.view)
    if view is None:
        raise SqlToolError("sql_unknown_object")
    if not (1 <= len(spec.select) <= 8 and len(spec.filters) <= 8 and len(spec.group_by) <= 3):
        raise SqlToolError("sql_spec_invalid")
    if len(spec.order_by) > 2 or not 1 <= spec.limit <= 200:
        raise SqlToolError("sql_spec_invalid")

    labels: list[str] = []
    plain: list[str] = []
    has_agg = False
    for item in spec.select:
        if isinstance(item, str):
            _column_type(view, item)
            plain.append(item)
        else:
            if item.agg not in catalog.aggregates:
                raise SqlToolError("sql_function_denied")
            has_agg = True
            if item.column == "*":
                if item.agg != "count":
                    raise SqlToolError("sql_type_mismatch")
            else:
                col_type = _column_type(view, item.column)
                if item.agg in ("sum", "avg") and col_type not in ("int", "real"):
                    raise SqlToolError("sql_type_mismatch")
        labels.append(select_label(item))
    if len(set(labels)) != len(labels):
        raise SqlToolError("sql_spec_invalid")

    for name in spec.group_by:
        _column_type(view, name)
    if len(set(spec.group_by)) != len(spec.group_by):
        raise SqlToolError("sql_spec_invalid")
    if (has_agg or spec.group_by) and not set(plain) <= set(spec.group_by):
        raise SqlToolError("sql_spec_invalid")

    for flt in spec.filters:
        col_type = _column_type(view, flt.column)
        is_list = isinstance(flt.value, list)
        if flt.op == "in":
            if not is_list or not 1 <= len(flt.value) <= MAX_IN:
                raise SqlToolError("sql_spec_invalid")
        elif flt.op == "between":
            if not is_list or len(flt.value) != 2:
                raise SqlToolError("sql_spec_invalid")
        elif is_list:
            raise SqlToolError("sql_spec_invalid")
        if flt.op == "prefix" and col_type != "text":
            raise SqlToolError("sql_type_mismatch")
        for value in flt.value if is_list else [flt.value]:
            _check_value(col_type, value)

    for order in spec.order_by:
        if order.column not in labels:
            raise SqlToolError("sql_unknown_object")
    return view
