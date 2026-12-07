"""ApprovingToolSource: write tool calls become real approval requests (ADR-0029 D6, D8)."""

import asyncio
import logging
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_tools.tooling import (
    ApprovingToolSource,
    FunctionToolSource,
    InMemoryApprovalStore,
    ToolDescriptor,
    ToolError,
    approving,
    args_sha256,
    canonical_args,
    schema_sha256,
)

T0 = datetime(2026, 11, 28, tzinfo=UTC)
SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
OTHER = Scope(tenant_id="8f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
SECRET_ARG = "sekret-arg-value-42"
RUN = "run-1"


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def descriptor(name, *, read_only):
    schema = {
        "type": "object",
        "properties": {"to": {"type": "string", "maxLength": 40}},
        "required": ["to"],
        "additionalProperties": False,
    }
    return ToolDescriptor(
        name=name,
        description="Operator tool",
        input_schema=schema,
        input_schema_sha256=schema_sha256(schema),
        read_only=read_only,
        timeout_s=2,
        max_result_chars=256,
    )


class Env:
    def __init__(self, ttl_s=900):
        self.clock = Clock()
        self.uow = InMemoryUnitOfWorkFactory()
        self.ran = []

        async def send(scope, actor, args):
            self.ran.append(("send", actor, dict(args)))
            return "sent"

        async def peek(scope, actor, args):
            self.ran.append(("peek", actor, dict(args)))
            return "peeked"

        tools = {
            "send": (descriptor("send", read_only=False), send),
            "peek": (descriptor("peek", read_only=True), peek),
        }
        self.gate = approving(
            lambda store: FunctionToolSource("src", SCOPE, tools, store, self.clock),
            uow=self.uow,
            run_id=RUN,
            clock=self.clock,
            ttl_s=ttl_s,
        )

    async def requests(self):
        async with self.uow(read_only=True) as uow:
            return await uow.approvals.list(SCOPE, now=self.clock.now)

    async def decide(self, approval_id, args, *, approve=True):
        async with self.uow() as uow:
            await uow.approvals.decide(
                SCOPE, approval_id, approve=approve, args_sha256=args_sha256(args), actor="boss", now=self.clock.now
            )
            await uow.commit()


async def code_of(awaitable):
    with pytest.raises(ToolError) as caught:
        await awaitable
    return caught.value


def test_pending_request_created_once_with_canonical_args_and_run_id():
    async def run():
        env = Env()
        args = {"to": SECRET_ARG}
        first = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        assert first.code == "approval_pending" and first.approval_id
        stored = await env.requests()
        assert len(stored) == 1
        assert stored[0].id == first.approval_id and stored[0].status == "pending"
        assert stored[0].args_json == canonical_args(args).decode("ascii")
        assert stored[0].run_id == RUN and stored[0].call_actor == "alice" and stored[0].source_id == "src"
        again = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        assert again.code == "approval_pending" and again.approval_id == first.approval_id
        assert len(await env.requests()) == 1
        assert env.ran == []

    asyncio.run(run())


def test_approved_call_runs_through_real_guard_and_scopes_do_not_reuse():
    async def run():
        env = Env()
        args = {"to": "bob"}
        pending = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        await env.decide(pending.approval_id, args)
        result = await env.gate.call(SCOPE, "alice", "send", args)
        assert result.text == "sent" and env.ran == [("send", "alice", args)]
        # changed args: a new pending request with a new ID
        changed = await code_of(env.gate.call(SCOPE, "alice", "send", {"to": "carol"}))
        assert changed.code == "approval_pending" and changed.approval_id != pending.approval_id
        # other actor: no reuse
        other_actor = await code_of(env.gate.call(SCOPE, "mallory", "send", args))
        assert other_actor.code == "approval_pending" and other_actor.approval_id != pending.approval_id
        # other scope: the source is bound to one scope, so no request and no run
        wrong_scope = await code_of(env.gate.call(OTHER, "alice", "send", args))
        assert wrong_scope.code == "tool_scope_mismatch"
        assert len(await env.requests()) == 3
        assert len(env.ran) == 1

    asyncio.run(run())


def test_rejected_stays_denied_for_same_args():
    async def run():
        env = Env()
        args = {"to": "bob"}
        pending = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        await env.decide(pending.approval_id, args, approve=False)
        for _ in range(2):
            denied = await code_of(env.gate.call(SCOPE, "alice", "send", args))
            assert denied.code == "approval_denied" and denied.approval_id == pending.approval_id
        assert len(await env.requests()) == 1
        # changed arguments get a fresh request
        fresh = await code_of(env.gate.call(SCOPE, "alice", "send", {"to": "bob2"}))
        assert fresh.code == "approval_pending"
        assert env.ran == []

    asyncio.run(run())


def test_pending_expires_and_new_request_is_created():
    async def run():
        env = Env(ttl_s=60)
        args = {"to": "bob"}
        pending = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        env.clock.now = T0 + timedelta(seconds=60)
        expired = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        assert expired.code == "approval_expired"
        assert expired.approval_id and expired.approval_id != pending.approval_id
        again = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        assert again.code == "approval_pending" and again.approval_id == expired.approval_id
        assert len(await env.requests()) == 2

    asyncio.run(run())


def test_approved_past_expiry_needs_a_new_request():
    async def run():
        env = Env(ttl_s=60)
        args = {"to": "bob"}
        pending = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        await env.decide(pending.approval_id, args)
        assert (await env.gate.call(SCOPE, "alice", "send", args)).text == "sent"
        env.clock.now = T0 + timedelta(seconds=61)
        expired = await code_of(env.gate.call(SCOPE, "alice", "send", args))
        assert expired.code == "approval_expired" and expired.approval_id != pending.approval_id
        assert len(env.ran) == 1

    asyncio.run(run())


def test_read_only_and_unknown_tools_pass_through_without_requests():
    async def run():
        env = Env()
        result = await env.gate.call(SCOPE, "alice", "peek", {"to": "bob"})
        assert result.text == "peeked"
        missing = await code_of(env.gate.call(SCOPE, "alice", "nope", {"to": "bob"}))
        assert missing.code == "tool_not_allowed"
        assert await env.requests() == []
        assert [t.name for t in env.gate.list_tools()] == ["send", "peek"]
        assert (env.gate.source_id, env.gate.scope) == ("src", SCOPE)

    asyncio.run(run())


def test_oversized_or_invalid_args_create_no_request():
    async def run():
        env = Env()
        big = await code_of(env.gate.call(SCOPE, "alice", "send", {"to": "x" * (16 * 1024 + 1)}))
        assert big.code == "tool_args_invalid"
        bad = await code_of(env.gate.call(SCOPE, "alice", "send", {"to": 1.5}))
        assert bad.code == "tool_args_invalid"
        assert await env.requests() == []

    asyncio.run(run())


def test_schema_invalid_args_or_tampered_descriptor_create_no_request():
    async def run():
        env = Env()
        for bad in ({}, {"to": "x", "extra": "y"}, {"to": 5}):
            err = await code_of(env.gate.call(SCOPE, "alice", "send", bad))
            assert err.code == "tool_args_invalid"
        assert await env.requests() == []
        tampered = descriptor("send", read_only=False)
        object.__setattr__(tampered, "input_schema_sha256", "0" * 64)

        class Inner:
            _approvals = None
            source_id = "src"
            scope = SCOPE

            def list_tools(self):
                return (tampered,)

        gate = approving(lambda store: _with_store(Inner(), store), uow=env.uow, run_id=None, clock=env.clock)
        err = await code_of(gate.call(SCOPE, "alice", "send", {"to": "bob"}))
        assert err.code == "tool_schema_changed"
        assert await env.requests() == []

    asyncio.run(run())


def _with_store(inner, store):
    inner._approvals = store
    return inner


def test_caller_supplied_approval_id_is_ignored_for_write_tools():
    async def run():
        env = Env()
        err = await code_of(env.gate.call(SCOPE, "alice", "send", {"to": "bob"}, approval_id="forged"))
        assert err.code == "approval_pending"
        assert env.ran == []

    asyncio.run(run())


def test_errors_and_logs_contain_no_args(caplog):
    async def run():
        env = Env(ttl_s=60)
        args = {"to": SECRET_ARG}
        with caplog.at_level(logging.DEBUG):
            first = await code_of(env.gate.call(SCOPE, "alice", "send", args))
            await env.decide(first.approval_id, args, approve=False)
            denied = await code_of(env.gate.call(SCOPE, "alice", "send", args))
            env.clock.now = T0 + timedelta(seconds=61)
            second = await code_of(env.gate.call(SCOPE, "alice", "send", {"to": SECRET_ARG + "2"}))
            assert second.code == "approval_pending"
        for error in (first, denied, second):
            assert SECRET_ARG not in str(error) and SECRET_ARG not in repr(error)
            assert SECRET_ARG not in repr(vars(error))
        assert SECRET_ARG not in caplog.text

    asyncio.run(run())


def test_gate_cannot_be_built_directly_or_with_a_different_store():
    env = Env()
    inner = env.gate._inner
    with pytest.raises(TypeError):
        ApprovingToolSource(inner, uow=env.uow, approvals=env.gate._approvals, run_id=None, clock=env.clock)

    def foreign(_store):
        own = InMemoryApprovalStore()
        return FunctionToolSource("src", SCOPE, {}, own, env.clock)

    with pytest.raises(ToolError) as caught:
        approving(foreign, uow=env.uow, run_id=None, clock=env.clock)
    assert caught.value.code == "approval_not_configured"


def test_factory_shares_one_store_between_gate_and_inner():
    env = Env()
    assert env.gate._inner._approvals is env.gate._approvals


# ---- MCP source behind the gate (local stdio fixture server, as in test_mcp_source) ---------------------------

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "mcp_fixture_server.py"


def test_mcp_source_behind_gate_pending_approve_then_succeeds(tmp_path):
    import importlib.util

    pytest.importorskip("mcp")
    from rag_foundry_tools.mcp import McpServerConfig, McpToolSource

    spec = importlib.util.spec_from_file_location("mcp_fixture_server", FIXTURE)
    fx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fx)
    note = ToolDescriptor(
        name="delete_note",
        description="Delete a note",
        input_schema=fx.NOTE_SCHEMA,
        input_schema_sha256=schema_sha256(fx.NOTE_SCHEMA),
        read_only=False,
        timeout_s=3.0,
        max_result_chars=2000,
    )
    cfg_args = ["-I", str(FIXTURE), "--stdio"]
    for flag, name in (("--pid-file", "pid"), ("--call-log", "calls"), ("--switch-file", "switch")):
        cfg_args += [flag, str(tmp_path / name)]
    config = McpServerConfig(
        source_id="mcp_local",
        scope=SCOPE,
        tools=(note,),
        command=sys.executable,
        args=tuple(cfg_args),
        env_names=(),
        connect_timeout_s=20,
        read_timeout_s=15,
    )

    async def run():
        clock = Clock()
        uow = InMemoryUnitOfWorkFactory()
        holder = {}

        def build(store):
            holder["inner"] = McpToolSource(config, store, clock, None)
            return holder["inner"]

        gate = approving(build, uow=uow, run_id=RUN, clock=clock)
        args = {"note_id": 3}
        async with holder["inner"]:
            pending = await code_of(gate.call(SCOPE, "alice", "delete_note", args))
            assert pending.code == "approval_pending"
            async with uow() as u:
                await u.approvals.decide(
                    SCOPE, pending.approval_id, approve=True, args_sha256=args_sha256(args), actor="boss", now=clock.now
                )
                await u.commit()
            assert (await gate.call(SCOPE, "alice", "delete_note", args)).text == "deleted:3"
            other = await code_of(gate.call(SCOPE, "alice", "delete_note", {"note_id": 4}))
            assert other.code == "approval_pending" and other.approval_id != pending.approval_id

    asyncio.run(run())
    calls = (tmp_path / "calls").read_text().split()
    assert calls == ["delete_note"]


def test_gated_call_without_actor_fails_before_any_store_access():
    async def run():
        env = Env()
        for actor in ("", None):
            error = await code_of(env.gate.call(SCOPE, actor, "send", {"to": "bob"}))
            assert error.code == "actor_required" and error.approval_id is None
        assert await env.requests() == [] and env.ran == []
        result = await env.gate.call(SCOPE, "", "peek", {"to": "bob"})  # read-only is unaffected
        assert result.text == "peeked"

    asyncio.run(run())
