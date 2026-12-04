"""Result of an R43 constrained SQL answer: query, lineage and bounds stay visible next to the answer."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class SqlAnswer(BaseModel):
    """A readonly-datasource answer. It is not corpus evidence: it never carries citation anchors.

    `compiled_sql` is the parameterised statement (values are bound, never inlined). `lineage` names the datasource,
    view, view version, spec and statement hashes and the time of the read. `rows` holds at most `max_answer_rows`
    rows; `truncated` says that more rows existed than were shown.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    origin: Literal["sql"] = "sql"
    status: Literal["answered", "abstained"]
    reason: str | None = None
    answer: str | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    truncated: bool = False
    compiled_sql: str | None = None
    lineage: dict[str, Any] = {}
    warnings: tuple[str, ...] = ()
