"""Allowlisted catalogue of queryable views. Names come only from here, never from the model."""

import re
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
ColumnType = Literal["text", "int", "real", "date"]
ALLOWED_AGGREGATES = frozenset({"count", "sum", "avg", "min", "max"})
_FROZEN = ConfigDict(frozen=True, extra="forbid")


def _check_name(value: str) -> str:
    if not _NAME.match(value):
        raise ValueError("invalid identifier")
    return value


class ViewSpec(BaseModel):
    """One queryable view. Scope columns exist in the view but are never listed in `columns`."""

    model_config = _FROZEN
    name: str
    version: int = Field(ge=1)
    description: str = Field(max_length=200)
    columns: Mapping[str, ColumnType]
    tenant_column: str
    project_column: str
    base_tables: tuple[str, ...] = ()

    @field_validator("name", "tenant_column", "project_column")
    @classmethod
    def _name_ok(cls, value: str) -> str:
        return _check_name(value)

    @field_validator("base_tables")
    @classmethod
    def _tables_ok(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for table in value:
            _check_name(table)
        return value

    @field_validator("description")
    @classmethod
    def _ascii(cls, value: str) -> str:
        if not value.isascii():
            raise ValueError("description must be ASCII")
        return value

    @model_validator(mode="after")
    def _shape(self) -> "ViewSpec":
        if not self.columns or len(self.columns) > 64:
            raise ValueError("1..64 columns")
        for column in self.columns:
            _check_name(column)
        if self.tenant_column == self.project_column:
            raise ValueError("scope columns must differ")
        if {self.tenant_column, self.project_column} & set(self.columns):
            raise ValueError("scope columns are hidden and must not be listed in columns")
        return self


class SqlCatalog(BaseModel):
    model_config = _FROZEN
    datasource_id: str
    views: tuple[ViewSpec, ...]
    aggregates: frozenset[str] = frozenset({"count"})

    @field_validator("datasource_id")
    @classmethod
    def _ds_ok(cls, value: str) -> str:
        return _check_name(value)

    @field_validator("aggregates")
    @classmethod
    def _agg_ok(cls, value: frozenset[str]) -> frozenset[str]:
        if not value <= ALLOWED_AGGREGATES:
            raise ValueError("aggregate outside the allowlist")
        return value

    @model_validator(mode="after")
    def _unique(self) -> "SqlCatalog":
        names = [view.name for view in self.views]
        if len(set(names)) != len(names):
            raise ValueError("duplicate view")
        return self

    def view(self, name: str) -> ViewSpec | None:
        for candidate in self.views:
            if candidate.name == name:
                return candidate
        return None

    def model_view(self) -> list[dict]:
        """What the model may see: no scope columns, no base tables."""
        return [
            {
                "name": v.name,
                "description": v.description,
                "columns": dict(v.columns),
                "aggregates": sorted(self.aggregates),
            }
            for v in self.views
        ]
