"""In-process async function source for shared tool guard policy."""

import inspect
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Any

from rag_foundry_domain.documents import Scope

from rag_foundry_tools.tooling.approval import ApprovalStore
from rag_foundry_tools.tooling.errors import ToolError
from rag_foundry_tools.tooling.guard import guard_call
from rag_foundry_tools.tooling.result import ToolResult
from rag_foundry_tools.tooling.spec import ToolDescriptor

ToolCallable = Callable[[Scope, str, Mapping[str, Any]], Awaitable[str]]


class FunctionToolSource:
    def __init__(
        self,
        source_id: str,
        scope: Scope,
        tools: Mapping[str, tuple[ToolDescriptor, ToolCallable]],
        approvals: ApprovalStore,
        clock: Callable[[], datetime],
    ) -> None:
        self.source_id = source_id
        self.scope = scope
        self._approvals = approvals
        self._clock = clock
        self._tools: dict[str, tuple[ToolDescriptor, ToolCallable]] = {}
        for name, pair in tools.items():
            descriptor, fn = pair
            if name != descriptor.name:
                raise TypeError("tool mapping name mismatch")
            is_async = inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(type(fn).__call__)
            if not is_async:
                raise TypeError("tool callable must be async")
            self._tools[name] = (descriptor, fn)

    def list_tools(self) -> tuple[ToolDescriptor, ...]:
        return tuple(descriptor for descriptor, _ in self._tools.values())

    async def call(
        self,
        scope: Scope,
        actor: str,
        name: str,
        args: Mapping[str, Any],
        *,
        approval_id: str | None = None,
    ) -> ToolResult:
        entry = self._tools.get(name)
        if entry is None:
            raise ToolError("tool_not_allowed")
        descriptor, fn = entry
        return await guard_call(
            source_id=self.source_id,
            source_scope=self.scope,
            call_scope=scope,
            actor=actor,
            descriptor=descriptor,
            args=args,
            invoke=lambda checked: fn(scope, actor, checked),
            approvals=self._approvals,
            approval_id=approval_id,
            now=self._clock,
        )
