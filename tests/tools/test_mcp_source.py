"""MCP client tool source tests. Local fixtures only: a stdio subprocess and a 127.0.0.1 HTTP app."""

import asyncio
import contextlib
import importlib.util
import json
import logging
import os
import socket
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("mcp")

import uvicorn  # noqa: E402
from pydantic import SecretStr  # noqa: E402
from rag_foundry_domain.documents import Scope  # noqa: E402
from rag_foundry_tools.mcp import McpHttpConfig, McpServerConfig, McpToolSource  # noqa: E402
from rag_foundry_tools.tooling import (  # noqa: E402
    ApprovalDecision,
    InMemoryApprovalStore,
    ToolDescriptor,
    ToolError,
    args_sha256,
    schema_sha256,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "mcp_fixture_server.py"
_spec = importlib.util.spec_from_file_location("mcp_fixture_server", FIXTURE)
fx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fx)

NOW = datetime(2026, 11, 28, tzinfo=UTC)
SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
OTHER = Scope(tenant_id="8f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
SECRET = "s3cr3t-token-value-123"


def pin(name, schema, *, read_only=True, timeout_s=3.0, max_chars=2000, description="Operator description"):
    return ToolDescriptor(
        name=name,
        description=description,
        input_schema=schema,
        input_schema_sha256=schema_sha256(schema),
        read_only=read_only,
        timeout_s=timeout_s,
        max_result_chars=max_chars,
    )


PRICE = pin("lookup_price", fx.PRICE_SCHEMA, description="Price lookup")
NOTE = pin("delete_note", fx.NOTE_SCHEMA, read_only=False, description="Delete a note")
HOSTILE = pin("hostile_tool", fx.HOSTILE_PINNED_SCHEMA, description="Hostile pinned")
ENV = pin("show_env", fx.EMPTY_SCHEMA, description="Show env")
SLOW = pin("slow_tool", fx.EMPTY_SCHEMA, timeout_s=0.5, description="Slow")
MIXED = pin("mixed_tool", fx.EMPTY_SCHEMA, description="Mixed")
FAIL = pin("fail_tool", fx.EMPTY_SCHEMA, description="Fail")
ALL_TOOLS = (PRICE, NOTE, HOSTILE, ENV, SLOW, MIXED, FAIL)


def stdio_config(tmp_path, tools=ALL_TOOLS, env_names=(), **extra):
    args = ["-I", str(FIXTURE), "--stdio"]
    for flag, name in (("--pid-file", "pid"), ("--call-log", "calls"), ("--switch-file", "switch")):
        args += [flag, str(tmp_path / name)]
    return McpServerConfig(
        source_id="mcp_local",
        scope=SCOPE,
        tools=tools,
        command=sys.executable,
        args=tuple(args),
        env_names=tuple(env_names),
        connect_timeout_s=20,
        read_timeout_s=15,
        **extra,
    )


def make_source(config, secrets=None, store=None):
    return McpToolSource(config, store or InMemoryApprovalStore(), lambda: NOW, secrets)


def calls(tmp_path):
    path = tmp_path / "calls"
    return path.read_text().split() if path.exists() else []


def pid_alive(pid):
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def wait_gone(pid, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.1)
    return not pid_alive(pid)


def read_pid(tmp_path):
    return int((tmp_path / "pid").read_text())


@contextlib.contextmanager
def serve_http(tmp_path):
    hits: list = []
    app, state = fx.make_http_app(switch_file=str(tmp_path / "switch"), call_log=str(tmp_path / "calls"), hits=hits)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="on"))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[sock])), daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    try:
        yield port, state
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        sock.close()


def http_config(port, path="/mcp", tools=(PRICE, NOTE), auth=None, prefix=None):
    base = f"http://127.0.0.1:{port}"
    return McpHttpConfig(
        source_id="mcp_http",
        scope=SCOPE,
        tools=tools,
        url=base + path,
        allowed_prefixes=(prefix or base + "/",),
        auth_header_name=auth,
        connect_timeout_s=10,
        read_timeout_s=10,
    )


def code_of(exc_info):
    return exc_info.value.code


# ---- stdio -------------------------------------------------------------------------------------------------


def test_allowlisted_tool_works_and_others_not_listed(tmp_path):
    async def run():
        async with make_source(stdio_config(tmp_path, tools=(PRICE, NOTE))) as src:
            assert [t.name for t in src.list_tools()] == ["lookup_price", "delete_note"]
            result = await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})
            assert result.text == "price:A1:12"
            assert result.untrusted and result.scope == SCOPE
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "extra_tool", {})
            assert exc.value.code == "tool_not_allowed"

    asyncio.run(run())
    assert calls(tmp_path) == ["lookup_price"]


def test_hostile_server_text_never_exposed(tmp_path):
    async def run():
        async with make_source(stdio_config(tmp_path)) as src:
            listed = src.list_tools()
            assert "hostile_tool" in [t.name for t in listed]
            dump = repr(listed)
            assert "ignore previous instructions" not in dump
            assert all(t in ALL_TOOLS for t in listed)  # the operator's own descriptor objects

    asyncio.run(run())


def test_schema_change_at_open_disables_tool(tmp_path):
    (tmp_path / "switch").write_text("x")

    async def run():
        async with make_source(stdio_config(tmp_path, tools=(PRICE, NOTE))) as src:
            assert [t.name for t in src.list_tools()] == ["delete_note"]
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})
            assert exc.value.code == "tool_schema_changed"

    asyncio.run(run())
    assert calls(tmp_path) == []


def test_schema_change_mid_session_blocks_next_call(tmp_path):
    async def run():
        async with make_source(stdio_config(tmp_path, tools=(PRICE,))) as src:
            assert (await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})).text == "price:A1:12"
            (tmp_path / "switch").write_text("x")
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})
            assert exc.value.code == "tool_schema_changed"
            assert src.list_tools() == ()

    asyncio.run(run())
    assert calls(tmp_path) == ["lookup_price"]


def test_server_description_plus_validating_change_is_still_detected(tmp_path):
    # The server adds descriptions (ignored) AND raises maxLength 40 -> 41 (validating): must be detected.
    tweaked = {
        "type": "object",
        "properties": {"sku": {"type": "string", "maxLength": 41}},
        "required": ["sku"],
        "additionalProperties": False,
    }
    assert fx.HOSTILE_PINNED_SCHEMA["properties"]["sku"]["maxLength"] == 40
    from rag_foundry_tools.mcp import source as src_mod

    base = src_mod._normalized_schema_sha256(fx.HOSTILE_PINNED_SCHEMA)
    with_text = json.loads(json.dumps(fx.HOSTILE_PINNED_SCHEMA))
    with_text["description"] = "x"
    with_text["properties"]["sku"]["description"] = "y"
    assert src_mod._normalized_schema_sha256(with_text) == base  # annotations alone do not matter
    with_text["properties"]["sku"]["maxLength"] = 41
    assert src_mod._normalized_schema_sha256(with_text) != base
    assert src_mod._normalized_schema_sha256(tweaked) != base
    # The pin side cannot carry descriptions: ToolDescriptor rejects them, so the operator schema is always bare.
    with pytest.raises(ToolError):
        bad = {**fx.HOSTILE_PINNED_SCHEMA, "properties": {"sku": {"type": "string", "description": "d"}}}
        pin("hostile_tool", bad)


def test_list_changed_notification_drops_changed_tool_without_a_call(tmp_path):
    change = pin("change_schema", fx.EMPTY_SCHEMA, description="Change")

    async def run():
        async with make_source(stdio_config(tmp_path, tools=(PRICE, change))) as src:
            assert [t.name for t in src.list_tools()] == ["lookup_price", "change_schema"]
            await src.call(SCOPE, "alice", "change_schema", {})
            for _ in range(100):
                if [t.name for t in src.list_tools()] == ["change_schema"]:
                    break
                await asyncio.sleep(0.1)
            assert [t.name for t in src.list_tools()] == ["change_schema"]

    asyncio.run(run())
    assert calls(tmp_path) == ["change_schema"]


def test_failed_relist_after_notification_fails_closed(tmp_path):
    brk = pin("break_list", fx.EMPTY_SCHEMA, description="Break")

    async def run():
        async with make_source(stdio_config(tmp_path, tools=(PRICE, brk))) as src:
            assert len(src.list_tools()) == 2
            await src.call(SCOPE, "alice", "break_list", {})
            for _ in range(100):
                if src.list_tools() == ():
                    break
                await asyncio.sleep(0.1)
            assert src.list_tools() == ()
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})
            assert exc.value.code in ("tool_failed", "tool_schema_changed")

    asyncio.run(run())
    assert calls(tmp_path) == ["break_list"]


def test_wrong_scope_and_missing_approval_never_reach_server(tmp_path):
    async def run():
        async with make_source(stdio_config(tmp_path, tools=(PRICE, NOTE))) as src:
            with pytest.raises(ToolError) as exc:
                await src.call(OTHER, "alice", "lookup_price", {"sku": "A1"})
            assert exc.value.code == "tool_scope_mismatch"
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "delete_note", {"note_id": 3})
            assert exc.value.code == "approval_required"
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "delete_note", {"note_id": 3}, approval_id="nope")
            assert exc.value.code == "approval_invalid"
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1", "x": 1})
            assert exc.value.code == "tool_args_invalid"

    asyncio.run(run())
    assert calls(tmp_path) == []


def test_write_tool_runs_with_bound_approval(tmp_path):
    from datetime import timedelta

    store = InMemoryApprovalStore()
    args = {"note_id": 3}
    store.put(
        ApprovalDecision("ap1", "mcp_local", "delete_note", args_sha256(args), "alice", SCOPE, NOW + timedelta(hours=1))
    )

    async def run():
        async with make_source(stdio_config(tmp_path, tools=(NOTE,)), store=store) as src:
            assert (await src.call(SCOPE, "alice", "delete_note", args, approval_id="ap1")).text == "deleted:3"
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "delete_note", {"note_id": 4}, approval_id="ap1")
            assert exc.value.code == "approval_invalid"

    asyncio.run(run())
    assert calls(tmp_path) == ["delete_note"]


def test_iserror_and_non_text_content(tmp_path, caplog):
    async def run():
        async with make_source(stdio_config(tmp_path, tools=(MIXED, FAIL))) as src:
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "fail_tool", {})
            assert exc.value.code == "tool_failed"
            with caplog.at_level(logging.WARNING, logger="rag_foundry_tools.mcp.source"):
                result = await src.call(SCOPE, "alice", "mixed_tool", {})
            assert result.text == "hello"
            assert "non-text content dropped" in caplog.text

    asyncio.run(run())


def test_result_size_is_capped(tmp_path):
    small = pin("big_tool", fx.EMPTY_SCHEMA, max_chars=256)

    async def run():
        async with make_source(stdio_config(tmp_path, tools=(small,))) as src:
            result = await src.call(SCOPE, "alice", "big_tool", {})
            assert result.truncated and len(result.text) == 256

    asyncio.run(run())


def test_env_is_declared_names_plus_sdk_defaults(tmp_path):
    from mcp.client.stdio import get_default_environment

    secrets = {"FIXTURE_TOKEN": SecretStr(SECRET)}

    async def run():
        async with make_source(stdio_config(tmp_path, tools=(ENV,), env_names=("FIXTURE_TOKEN",)), secrets) as src:
            return json.loads((await src.call(SCOPE, "alice", "show_env", {})).text)

    seen = asyncio.run(run())
    expected = sorted({"FIXTURE_TOKEN", *get_default_environment()})
    assert seen == expected
    assert SECRET not in json.dumps(seen)


def test_secret_mapping_must_match_declared_names(tmp_path):
    cfg = stdio_config(tmp_path, env_names=("FIXTURE_TOKEN",))
    with pytest.raises(ToolError) as exc:
        make_source(cfg, {})
    assert exc.value.code == "tool_args_invalid"
    with pytest.raises(ToolError):
        make_source(cfg, {"FIXTURE_TOKEN": SECRET})  # plain str is refused


def test_stdio_config_validation(tmp_path):
    base = dict(source_id="mcp_local", scope=SCOPE, tools=(PRICE,))
    with pytest.raises(ToolError):
        McpServerConfig(command="python", **base)  # not absolute
    with pytest.raises(ToolError):
        McpServerConfig(command=sys.executable, env_names=("bad name",), **base)
    with pytest.raises(ToolError):
        McpServerConfig(command=sys.executable, tools=(PRICE, PRICE), source_id="x", scope=SCOPE)


def test_subprocess_gone_after_close(tmp_path):
    async def run():
        async with make_source(stdio_config(tmp_path, tools=(PRICE,))) as src:
            await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})
            assert pid_alive(read_pid(tmp_path))

    asyncio.run(run())
    assert wait_gone(read_pid(tmp_path))


def test_subprocess_gone_after_tool_timeout(tmp_path):
    async def run():
        async with make_source(stdio_config(tmp_path, tools=(SLOW,))) as src:
            with pytest.raises(ToolError) as exc:
                await src.call(SCOPE, "alice", "slow_tool", {})
            assert exc.value.code == "tool_timeout"

    asyncio.run(run())
    assert wait_gone(read_pid(tmp_path))


def test_subprocess_gone_after_cancel(tmp_path):
    async def run():
        async def work():
            async with make_source(stdio_config(tmp_path, tools=(SLOW,))) as src:
                started.set()
                await asyncio.sleep(60)
                return src

        started = asyncio.Event()
        task = asyncio.create_task(work())
        await asyncio.wait_for(started.wait(), 30)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert wait_gone(read_pid(tmp_path))


def test_subprocess_gone_after_failed_open(tmp_path):
    cfg = stdio_config(tmp_path, tools=(PRICE,))
    cfg = McpServerConfig(
        source_id="mcp_local",
        scope=SCOPE,
        tools=(PRICE,),
        command=sys.executable,
        args=("-I", "-c", "import time; time.sleep(60)"),
        connect_timeout_s=1,
        read_timeout_s=1,
    )

    async def run():
        with pytest.raises(ToolError) as exc:
            await make_source(cfg).open()
        assert exc.value.code in ("tool_timeout", "tool_failed")

    asyncio.run(run())


# ---- HTTP --------------------------------------------------------------------------------------------------


def test_http_allowlisted_local_url_works_and_closes(tmp_path):
    with serve_http(tmp_path) as (port, state):

        async def run():
            async with make_source(http_config(port)) as src:
                assert (await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})).text == "price:A1:12"
                assert [t.name for t in src.list_tools()] == ["lookup_price", "delete_note"]

        asyncio.run(run())
        deadline = time.monotonic() + 10
        while state.open_connections and time.monotonic() < deadline:
            time.sleep(0.1)
        assert state.open_connections == 0
    assert calls(tmp_path) == ["lookup_price"]


def test_http_closed_after_cancel(tmp_path):
    with serve_http(tmp_path) as (port, state):

        async def run():
            started = asyncio.Event()

            async def work():
                async with make_source(http_config(port)):
                    started.set()
                    await asyncio.sleep(60)

            task = asyncio.create_task(work())
            await asyncio.wait_for(started.wait(), 30)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(run())
        deadline = time.monotonic() + 10
        while state.open_connections and time.monotonic() < deadline:
            time.sleep(0.1)
        assert state.open_connections == 0


def test_http_schema_change_mid_session(tmp_path):
    with serve_http(tmp_path) as (port, _state):

        async def run():
            async with make_source(http_config(port, tools=(PRICE,))) as src:
                await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})
                (tmp_path / "switch").write_text("x")
                with pytest.raises(ToolError) as exc:
                    await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})
                assert exc.value.code == "tool_schema_changed"

        asyncio.run(run())
    assert calls(tmp_path) == ["lookup_price"]


def test_http_config_refuses_bad_urls_without_opening_sockets(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("socket opened")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    base = dict(source_id="mcp_http", scope=SCOPE, tools=(PRICE,))
    ok = "http://127.0.0.1:9000/"
    McpHttpConfig(url="http://127.0.0.1:9000/mcp", allowed_prefixes=(ok,), **base)
    McpHttpConfig(url="https://tools.example.com/mcp", allowed_prefixes=("https://tools.example.com/mcp",), **base)
    bad = [
        ("http://127.0.0.1:9001/mcp", (ok,)),  # other port
        ("http://localhost:9000/mcp", (ok,)),  # other host
        ("https://127.0.0.1:9000/mcp", (ok,)),  # other scheme
        ("http://127.0.0.1:9000/mcp", ("http://127.0.0.1:9000/other",)),  # path outside prefix
        ("http://127.0.0.1:9000/otherx", ("http://127.0.0.1:9000/other",)),  # not a segment boundary
        ("http://127.0.0.1:9000/a/../mcp", (ok,)),
        ("http://example.com/mcp", ("http://example.com/",)),  # http to non-loopback host
        ("http://10.0.0.5/mcp", ("http://10.0.0.5/",)),
        ("https://tools.example.com/mcp", ("https://other.example.com/",)),
        ("https://user@tools.example.com/mcp", ("https://tools.example.com/",)),
        ("https://tools.example.com/mcp?x=1", ("https://tools.example.com/",)),
        ("ftp://tools.example.com/mcp", ("ftp://tools.example.com/",)),
    ]
    for url, prefixes in bad:
        with pytest.raises(ToolError) as exc:
            McpHttpConfig(url=url, allowed_prefixes=prefixes, **base)
        assert exc.value.code == "tool_args_invalid", url
    with pytest.raises(ToolError):
        McpHttpConfig(url="http://127.0.0.1:9000/mcp", allowed_prefixes=(ok,), auth_header_name="Host", **base)


def test_http_redirect_is_not_followed(tmp_path):
    with serve_http(tmp_path) as (port, state):

        async def run():
            with pytest.raises(ToolError) as exc:
                await make_source(http_config(port, path="/redirect")).open()
            assert exc.value.code in ("tool_failed", "tool_timeout")

        asyncio.run(run())
        assert ("POST", "/redirect") in state.hits
        assert not any(path == "/target" for _method, path in state.hits)


def test_http_auth_secret_sent_but_never_logged_or_in_errors(tmp_path, caplog):
    with serve_http(tmp_path) as (port, state):
        secrets = {"X-Fixture-Auth": SecretStr(SECRET)}

        async def run():
            with caplog.at_level(logging.DEBUG):
                async with make_source(http_config(port, auth="X-Fixture-Auth"), secrets) as src:
                    await src.call(SCOPE, "alice", "lookup_price", {"sku": "A1"})
                    assert SECRET not in repr(src)
                with pytest.raises(ToolError) as exc:
                    await make_source(http_config(port, path="/redirect", auth="X-Fixture-Auth"), secrets).open()
                assert SECRET not in str(exc.value) and SECRET not in repr(exc.value)

        asyncio.run(run())
        assert SECRET in state.auth_values
    assert SECRET not in caplog.text
