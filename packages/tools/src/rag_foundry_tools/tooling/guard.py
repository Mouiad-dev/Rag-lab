"""Shared policy checks applied before every tool source invocation."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from rag_foundry_domain.documents import Scope

from rag_foundry_tools.tooling.approval import ApprovalStore, check
from rag_foundry_tools.tooling.canonical import args_sha256, schema_sha256
from rag_foundry_tools.tooling.errors import ToolError
from rag_foundry_tools.tooling.result import ToolResult
from rag_foundry_tools.tooling.spec import ToolDescriptor


def _validate_args(schema: Mapping[str, Any], args: Mapping[str, Any]) -> None:
    if not isinstance(args, Mapping) or any(not isinstance(key, str) for key in args):
        raise ToolError("tool_args_invalid")
    props = schema["properties"]
    required = schema.get("required", [])
    if set(args) - set(props) or any(key not in args for key in required):
        raise ToolError("tool_args_invalid")
    for key, value in args.items():
        rule = props[key]
        expected = rule["type"]
        matches = {
            "string": lambda v: isinstance(v, str),
            "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "boolean": lambda v: isinstance(v, bool),
            "null": lambda v: v is None,
        }[expected](value)
        if not matches:
            raise ToolError("tool_args_invalid")
        if "enum" in rule and value not in rule["enum"]:
            raise ToolError("tool_args_invalid")
        if isinstance(value, str):
            if "maxLength" in rule and len(value) > rule["maxLength"]:
                raise ToolError("tool_args_invalid")
            if "minLength" in rule and len(value) < rule["minLength"]:
                raise ToolError("tool_args_invalid")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in rule and value < rule["minimum"]:
                raise ToolError("tool_args_invalid")
            if "maximum" in rule and value > rule["maximum"]:
                raise ToolError("tool_args_invalid")


def _aware_utc(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() == timedelta(0)


async def guard_call(
    *,
    source_id: str,
    source_scope: Scope,
    call_scope: Scope,
    actor: str,
    descriptor: ToolDescriptor,
    args: Mapping[str, Any],
    invoke: Callable[[Mapping[str, Any]], Awaitable[str]],
    approvals: ApprovalStore,
    approval_id: str | None,
    now: Callable[[], datetime],
) -> ToolResult:
    if descriptor.input_schema_sha256 != schema_sha256(descriptor.input_schema):
        raise ToolError("tool_schema_changed")
    if call_scope != source_scope:
        raise ToolError("tool_scope_mismatch")
    if not isinstance(args, Mapping):
        raise ToolError("tool_args_invalid")
    # Snapshot: validation, hashing, approval and the call all use this one object.
    frozen = dict(args)
    _validate_args(descriptor.input_schema, frozen)
    digest = args_sha256(frozen)
    clock_now = now()
    if not _aware_utc(clock_now):
        raise ToolError("approval_invalid")
    if not descriptor.read_only:
        if approval_id is None:
            raise ToolError("approval_required")
        decision = approvals.get(approval_id)
        if decision is None:
            raise ToolError("approval_invalid")
        check(decision, source_id, descriptor.name, frozen, actor, call_scope, clock_now)
    try:
        text = await asyncio.wait_for(invoke(frozen), timeout=descriptor.timeout_s)
    except TimeoutError:
        raise ToolError("tool_timeout") from None
    except Exception:
        # Any error raised by the tool (including a ToolError it forged) becomes tool_failed;
        # `from None` keeps tool text out of __cause__ and tracebacks.
        raise ToolError("tool_failed") from None
    if not isinstance(text, str):
        raise ToolError("tool_failed")
    fetched_at = now()
    if not _aware_utc(fetched_at):
        raise ToolError("tool_failed")
    capped = len(text) > descriptor.max_result_chars
    return ToolResult(
        source_id=source_id,
        tool=descriptor.name,
        args_sha256=digest,
        text=text[: descriptor.max_result_chars],
        truncated=capped,
        fetched_at=fetched_at,
        scope=call_scope,
    )
