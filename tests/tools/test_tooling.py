"""Tests for the framework-neutral guarded tool source."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_tools.tooling import (
    ApprovalDecision,
    FunctionToolSource,
    InMemoryApprovalStore,
    ToolDescriptor,
    ToolError,
    args_sha256,
    schema_sha256,
)

NOW = datetime(2026, 11, 28, tzinfo=UTC)
SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
OTHER_SCOPE = Scope(tenant_id="8f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")


def descriptor(*, read_only=True, schema=None, timeout_s=2, max_result_chars=256):
    schema = schema or {
        "type": "object",
        "properties": {"query": {"type": "string", "maxLength": 40}},
        "required": ["query"],
        "additionalProperties": False,
    }
    return ToolDescriptor(
        name="lookup",
        description="Operator defined lookup",
        input_schema=schema,
        input_schema_sha256=schema_sha256(schema),
        read_only=read_only,
        timeout_s=timeout_s,
        max_result_chars=max_result_chars,
    )


def source(fn, *, desc=None, store=None, source_id="source_a"):
    desc = desc or descriptor()
    return FunctionToolSource(
        source_id,
        SCOPE,
        {desc.name: (desc, fn)},
        store or InMemoryApprovalStore(),
        lambda: NOW,
    )


def assert_code(code, awaitable):
    with pytest.raises(ToolError) as caught:
        asyncio.run(awaitable)
    assert caught.value.code == code


def test_unknown_tool_extra_arg_wrong_type_and_float_arg_codes_and_hash_order():
    async def run(scope, actor, args):
        return "ok"

    tools = source(run)
    assert_code("tool_not_allowed", tools.call(SCOPE, "alice", "missing", {"query": "x"}))
    assert_code("tool_args_invalid", tools.call(SCOPE, "alice", "lookup", {"query": "x", "extra": 1}))
    assert_code("tool_args_invalid", tools.call(SCOPE, "alice", "lookup", {"query": 1}))

    float_schema = {
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    float_tools = source(run, desc=descriptor(schema=float_schema))
    assert_code("tool_args_invalid", float_tools.call(SCOPE, "alice", "lookup", {"value": 1.5}))
    assert args_sha256({"b": 2, "a": "x"}) == args_sha256({"a": "x", "b": 2})
    with pytest.raises(ToolError) as caught:
        args_sha256({"a": 1.0})
    assert caught.value.code == "tool_args_invalid"


def test_different_scope_is_denied_before_callable_runs():
    called = False

    async def run(scope, actor, args):
        nonlocal called
        called = True
        return "ok"

    assert_code("tool_scope_mismatch", source(run).call(OTHER_SCOPE, "alice", "lookup", {"query": "x"}))
    assert not called


def test_write_requires_approval_and_rejects_mismatched_bindings():
    called = False

    async def run(scope, actor, args):
        nonlocal called
        called = True
        return "written"

    store = InMemoryApprovalStore()
    tools = source(run, desc=descriptor(read_only=False), store=store)
    args = {"query": "x"}
    assert_code("approval_required", tools.call(SCOPE, "alice", "lookup", args))

    base = ApprovalDecision("id", "source_a", "lookup", args_sha256(args), "alice", SCOPE, NOW + timedelta(minutes=1))
    wrong = [
        ApprovalDecision(
            "id", "source_a", "lookup", args_sha256({"query": "y"}), "alice", SCOPE, NOW + timedelta(minutes=1)
        ),
        ApprovalDecision("id", "source_a", "lookup", args_sha256(args), "bob", SCOPE, NOW + timedelta(minutes=1)),
        ApprovalDecision(
            "id", "source_a", "lookup", args_sha256(args), "alice", OTHER_SCOPE, NOW + timedelta(minutes=1)
        ),
        ApprovalDecision("id", "source_b", "lookup", args_sha256(args), "alice", SCOPE, NOW + timedelta(minutes=1)),
        ApprovalDecision("id", "source_a", "other", args_sha256(args), "alice", SCOPE, NOW + timedelta(minutes=1)),
        ApprovalDecision("id", "source_a", "lookup", args_sha256(args), "alice", SCOPE, NOW - timedelta(seconds=1)),
    ]
    for decision in wrong:
        store.put(decision)
        assert_code("approval_invalid", tools.call(SCOPE, "alice", "lookup", args, approval_id="id"))
    assert_code("approval_invalid", tools.call(SCOPE, "alice", "lookup", args, approval_id="unknown"))

    store.put(base)
    result = asyncio.run(tools.call(SCOPE, "alice", "lookup", args, approval_id="id"))
    assert called
    assert result.text == "written"


def test_schema_hash_stable_across_key_order():
    left = {"type": "object", "properties": {"x": {"type": "string", "maxLength": 4}}, "additionalProperties": False}
    right = {"additionalProperties": False, "properties": {"x": {"maxLength": 4, "type": "string"}}, "type": "object"}
    assert schema_sha256(left) == schema_sha256(right)


def test_slow_callable_times_out_and_oversized_result_is_capped():
    async def slow_long(scope, actor, args):
        await asyncio.sleep(0.7)
        return "late"

    assert_code(
        "tool_timeout", source(slow_long, desc=descriptor(timeout_s=0.5)).call(SCOPE, "alice", "lookup", {"query": "x"})
    )

    async def large(scope, actor, args):
        return "z" * 300

    result = asyncio.run(source(large).call(SCOPE, "alice", "lookup", {"query": "x"}))
    assert result.text == "z" * 256
    assert result.truncated is True
    assert result.untrusted is True
    assert result.scope == SCOPE
    assert source(large).list_tools()[0].name == "lookup"


def test_descriptor_rejects_number_type_non_ascii_text_and_bad_pin():
    number_schema = {
        "type": "object",
        "properties": {"value": {"type": "number"}},
        "additionalProperties": False,
    }
    with pytest.raises(ToolError) as caught:
        descriptor(schema=number_schema)
    assert caught.value.code == "tool_args_invalid"
    good = descriptor()
    with pytest.raises(ToolError) as caught:
        ToolDescriptor(
            name="lookup",
            description="caf\u00e9",
            input_schema=good.input_schema,
            input_schema_sha256=good.input_schema_sha256,
            read_only=True,
            timeout_s=2,
            max_result_chars=256,
        )
    assert caught.value.code == "tool_args_invalid"
    with pytest.raises(ToolError) as caught:
        ToolDescriptor(
            name="lookup",
            description="ok",
            input_schema=good.input_schema,
            input_schema_sha256="0" * 64,
            read_only=True,
            timeout_s=2,
            max_result_chars=256,
        )
    assert caught.value.code == "tool_schema_changed"


def test_schema_mutated_after_pin_is_refused_before_call():
    called = False

    async def run(scope, actor, args):
        nonlocal called
        called = True
        return "ok"

    desc = descriptor()
    tools = source(run, desc=desc)
    desc.input_schema["properties"]["query"]["maxLength"] = 4000
    assert_code("tool_schema_changed", tools.call(SCOPE, "alice", "lookup", {"query": "x"}))
    assert not called


def test_sync_callable_is_rejected_at_construction():
    def blocking(scope, actor, args):
        return "ok"

    with pytest.raises(TypeError):
        source(blocking)


def test_naive_clock_makes_write_approval_invalid():
    async def run(scope, actor, args):
        return "ok"

    store = InMemoryApprovalStore()
    args = {"query": "x"}
    store.put(
        ApprovalDecision("id", "source_a", "lookup", args_sha256(args), "alice", SCOPE, NOW + timedelta(minutes=1))
    )
    desc = descriptor(read_only=False)
    tools = FunctionToolSource("source_a", SCOPE, {desc.name: (desc, run)}, store, lambda: datetime(2026, 11, 28))
    assert_code("approval_invalid", tools.call(SCOPE, "alice", "lookup", args, approval_id="id"))


def test_tool_exception_becomes_code_without_args_or_text():
    async def boom(scope, actor, args):
        raise RuntimeError("secret-canary " + args["query"])

    with pytest.raises(ToolError) as caught:
        asyncio.run(source(boom).call(SCOPE, "alice", "lookup", {"query": "arg-canary"}))
    assert caught.value.code == "tool_failed"
    assert str(caught.value) == "tool_failed"
    assert "canary" not in repr(caught.value.args)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_tool_cannot_forge_policy_codes():
    async def forged(scope, actor, args):
        raise ToolError("approval_required")

    assert_code("tool_failed", source(forged).call(SCOPE, "alice", "lookup", {"query": "x"}))


def test_enum_items_must_match_declared_type():
    schema = {
        "type": "object",
        "properties": {"flag": {"type": "boolean", "enum": [1]}},
        "additionalProperties": False,
    }
    with pytest.raises(ToolError) as caught:
        descriptor(schema=schema)
    assert caught.value.code == "tool_args_invalid"


def test_callable_receives_snapshot_of_validated_args():
    seen = {}

    async def run(scope, actor, args):
        seen.update(args)
        return "ok"

    args = {"query": "x"}
    result = asyncio.run(source(run).call(SCOPE, "alice", "lookup", args))
    assert seen == {"query": "x"}
    assert result.args_sha256 == args_sha256(args)
