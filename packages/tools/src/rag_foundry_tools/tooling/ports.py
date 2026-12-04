"""Framework-neutral tool source port."""

from collections.abc import Mapping
from typing import Protocol

from rag_foundry_domain.documents import Scope

from rag_foundry_tools.tooling.result import ToolResult
from rag_foundry_tools.tooling.spec import ToolDescriptor


class ToolSource(Protocol):
    source_id: str
    scope: Scope

    def list_tools(self) -> tuple[ToolDescriptor, ...]: ...

    async def call(
        self, scope: Scope, actor: str, name: str, args: Mapping[str, object], *, approval_id: str | None = None
    ) -> ToolResult: ...
