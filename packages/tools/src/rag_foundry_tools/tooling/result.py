"""Untrusted tool output with its source and scope provenance."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from rag_foundry_domain.documents import Scope


@dataclass(frozen=True)
class ToolResult:
    source_id: str
    tool: str
    args_sha256: str
    text: str
    truncated: bool
    fetched_at: datetime
    scope: Scope
    source_type: Literal["tool"] = field(default="tool", init=False)
    untrusted: Literal[True] = field(default=True, init=False)

    def __post_init__(self) -> None:
        if self.fetched_at.tzinfo is None or self.fetched_at.utcoffset() != timedelta(0):
            raise ValueError("fetched_at must be aware UTC")
