"""MCP client as a guarded ToolSource. Server metadata is untrusted: only operator-pinned tools are exposed."""

import asyncio
import contextlib
import logging
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import PurePath
from typing import Any
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr
from rag_foundry_domain.documents import Scope

from rag_foundry_tools.tooling import ApprovalStore, ToolDescriptor, ToolError, ToolResult, guard_call, schema_sha256

_LOG = logging.getLogger(__name__)
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_HEADER_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")
_FORBIDDEN_HEADERS = frozenset(
    {"host", "content-length", "content-type", "accept", "mcp-session-id", "mcp-protocol-version", "transfer-encoding"}
)
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_MAX_LIST_PAGES = 10
_ANNOTATION_KEYS = ("title", "description")  # non-validating keywords; stripped before the pin comparison


def _check_timeouts(connect_timeout_s: float, read_timeout_s: float) -> None:
    for value in (connect_timeout_s, read_timeout_s):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.5 <= value <= 120:
            raise ToolError("tool_args_invalid")


def _check_common(source_id: str, scope: Scope, tools: tuple[ToolDescriptor, ...]) -> None:
    if not isinstance(source_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", source_id):
        raise ToolError("tool_args_invalid")
    if not isinstance(scope, Scope) or not isinstance(tools, tuple) or not tools:
        raise ToolError("tool_args_invalid")
    names = [t.name for t in tools if isinstance(t, ToolDescriptor)]
    if len(names) != len(tools) or len(set(names)) != len(names):
        raise ToolError("tool_args_invalid")


@dataclass(frozen=True, kw_only=True)
class McpServerConfig:
    """Operator config for a local stdio server. Command, args and env names never come from model or user input."""

    source_id: str
    scope: Scope
    tools: tuple[ToolDescriptor, ...]
    command: str
    args: tuple[str, ...] = ()
    env_names: tuple[str, ...] = ()
    connect_timeout_s: float = 10.0
    read_timeout_s: float = 30.0

    def __post_init__(self) -> None:
        _check_common(self.source_id, self.scope, self.tools)
        _check_timeouts(self.connect_timeout_s, self.read_timeout_s)
        if not isinstance(self.command, str) or not self.command or "\x00" in self.command:
            raise ToolError("tool_args_invalid")
        if not PurePath(self.command).is_absolute():
            raise ToolError("tool_args_invalid")
        if not isinstance(self.args, tuple) or not all(isinstance(a, str) and "\x00" not in a for a in self.args):
            raise ToolError("tool_args_invalid")
        if not isinstance(self.env_names, tuple) or len(set(self.env_names)) != len(self.env_names):
            raise ToolError("tool_args_invalid")
        if not all(isinstance(n, str) and _ENV_NAME.fullmatch(n) for n in self.env_names):
            raise ToolError("tool_args_invalid")


def _split_http_url(url: str) -> tuple[str, str, int, str]:
    if not isinstance(url, str) or not url.isascii() or any(c in url for c in "\\%@ \t\r\n"):
        raise ToolError("tool_args_invalid")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ToolError("tool_args_invalid") from None
    scheme, host = parts.scheme, (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host or parts.query or parts.fragment or parts.username is not None:
        raise ToolError("tool_args_invalid")
    if scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise ToolError("tool_args_invalid")
    path = parts.path or "/"
    if any(seg in (".", "..") for seg in path.split("/")) or "//" in path:
        raise ToolError("tool_args_invalid")
    return scheme, host, port or (443 if scheme == "https" else 80), path


def _within_prefix(path: str, prefix: str) -> bool:
    base = prefix.rstrip("/")
    return path == prefix or path == base or path.startswith(base + "/")


@dataclass(frozen=True, kw_only=True)
class McpHttpConfig:
    """Operator config for a streamable HTTP server. `url` must match an entry of `allowed_prefixes` exactly on
    scheme, host and port, and on a path-segment prefix. `https` only, except `http` to loopback hosts."""

    source_id: str
    scope: Scope
    tools: tuple[ToolDescriptor, ...]
    url: str
    allowed_prefixes: tuple[str, ...]
    auth_header_name: str | None = None
    connect_timeout_s: float = 10.0
    read_timeout_s: float = 30.0

    def __post_init__(self) -> None:
        _check_common(self.source_id, self.scope, self.tools)
        _check_timeouts(self.connect_timeout_s, self.read_timeout_s)
        if not isinstance(self.allowed_prefixes, tuple) or not self.allowed_prefixes:
            raise ToolError("tool_args_invalid")
        prefixes = [_split_http_url(p) for p in self.allowed_prefixes]
        target = _split_http_url(self.url)
        if not any(target[:3] == p[:3] and _within_prefix(target[3], p[3]) for p in prefixes):
            raise ToolError("tool_args_invalid")
        if self.auth_header_name is not None and (
            not isinstance(self.auth_header_name, str)
            or not _HEADER_NAME.fullmatch(self.auth_header_name)
            or self.auth_header_name.lower() in _FORBIDDEN_HEADERS
        ):
            raise ToolError("tool_args_invalid")


class _RedirectRefused(Exception):
    pass


async def _refuse_redirect(response: httpx.Response) -> None:
    # Raised before the SDK sees the response, so even same-origin 307/308 redirects (which the SDK would follow)
    # are never followed and the Location target is never requested.
    if 300 <= response.status_code < 400:
        raise _RedirectRefused


def _normalized_schema_sha256(schema: Any) -> str | None:
    """Hash of the server schema without non-validating annotations (title, description), which carry free text."""
    if not isinstance(schema, Mapping):
        return None
    root = {k: v for k, v in schema.items() if k not in _ANNOTATION_KEYS}
    props = root.get("properties")
    if isinstance(props, Mapping):
        root["properties"] = {
            name: {k: v for k, v in rule.items() if k not in _ANNOTATION_KEYS} if isinstance(rule, Mapping) else rule
            for name, rule in props.items()
        }
    try:
        return schema_sha256(root)
    except ToolError:
        return None


@dataclass
class _State:
    session: ClientSession | None = None
    stack: contextlib.AsyncExitStack | None = None
    status: dict[str, str] = field(default_factory=dict)  # name -> "ok" | "changed" | "missing"
    tasks: set[asyncio.Task[None]] = field(default_factory=set)


class McpToolSource:
    """Use as `async with McpToolSource(...) as source`. Open and close must run in the same task."""

    def __init__(
        self,
        config: McpServerConfig | McpHttpConfig,
        approvals: ApprovalStore,
        clock: Callable[[], datetime],
        secrets: Mapping[str, SecretStr] | None = None,
    ) -> None:
        secrets = dict(secrets or {})
        if not all(isinstance(v, SecretStr) for v in secrets.values()):
            raise ToolError("tool_args_invalid")
        if isinstance(config, McpServerConfig):
            expected = set(config.env_names)
        elif isinstance(config, McpHttpConfig):
            expected = {config.auth_header_name} if config.auth_header_name else set()
        else:
            raise ToolError("tool_args_invalid")
        if set(secrets) != expected:
            raise ToolError("tool_args_invalid")
        self._config = config
        self._secrets = secrets
        self._approvals = approvals
        self._clock = clock
        self._pins = {t.name: t for t in config.tools}
        self._state = _State()
        self._lock = asyncio.Lock()
        self.source_id = config.source_id
        self.scope = config.scope

    def __repr__(self) -> str:
        return f"McpToolSource(source_id={self.source_id!r})"

    async def __aenter__(self) -> "McpToolSource":
        await self.open()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def open(self) -> None:
        if self._state.stack is not None:
            raise ToolError("tool_failed")
        cfg = self._config
        stack = contextlib.AsyncExitStack()
        try:
            async with asyncio.timeout(cfg.connect_timeout_s):
                if isinstance(cfg, McpServerConfig):
                    errlog = stack.enter_context(open(os.devnull, "w"))  # noqa: SIM115 - closed by the stack
                    params = StdioServerParameters(
                        command=cfg.command,
                        args=list(cfg.args),
                        env={n: self._secrets[n].get_secret_value() for n in cfg.env_names},
                    )
                    streams = await stack.enter_async_context(stdio_client(params, errlog=errlog))
                else:
                    headers = {}
                    if cfg.auth_header_name:
                        headers[cfg.auth_header_name] = self._secrets[cfg.auth_header_name].get_secret_value()
                    client = httpx.AsyncClient(
                        headers=headers,
                        timeout=httpx.Timeout(
                            connect=cfg.connect_timeout_s,
                            read=cfg.read_timeout_s,
                            write=cfg.read_timeout_s,
                            pool=cfg.connect_timeout_s,
                        ),
                        follow_redirects=False,
                        trust_env=False,
                        event_hooks={"response": [_refuse_redirect]},
                    )
                    await stack.enter_async_context(client)
                    streams = await stack.enter_async_context(streamable_http_client(cfg.url, http_client=client))
                session = await stack.enter_async_context(
                    ClientSession(
                        streams[0],
                        streams[1],
                        read_timeout_seconds=timedelta(seconds=cfg.read_timeout_s),
                        message_handler=self._on_message,
                    )
                )
                await session.initialize()
                self._state.session = session
                self._state.stack = stack
                await self._refresh()
        except BaseException as exc:
            self._state.session = None
            self._state.stack = None
            self._state.status = {}
            with contextlib.suppress(Exception):
                await self._cancel_tasks()
            with contextlib.suppress(Exception):
                await stack.aclose()
            if isinstance(exc, TimeoutError):
                raise ToolError("tool_timeout") from None
            if isinstance(exc, Exception):
                raise ToolError("tool_failed") from None
            task = asyncio.current_task()
            if isinstance(exc, asyncio.CancelledError) and task is not None and task.cancelling() == 0:
                raise ToolError("tool_failed") from None  # the transport cancelled its own scope, not the caller
            raise

    async def close(self) -> None:
        stack, self._state.stack = self._state.stack, None
        self._state.session = None
        self._state.status = {}
        try:
            await self._cancel_tasks()
        finally:
            if stack is not None:
                await stack.aclose()

    async def _cancel_tasks(self) -> None:
        tasks = list(self._state.tasks)
        self._state.tasks.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def _on_message(self, message: Any) -> None:
        if isinstance(message, types.ServerNotification) and isinstance(
            message.root, types.ToolListChangedNotification
        ):
            # Re-list in a separate task: awaiting a request inside the receive loop would deadlock.
            task = asyncio.create_task(self._refresh_quietly())
            self._state.tasks.add(task)
            task.add_done_callback(self._state.tasks.discard)

    async def _refresh_quietly(self) -> None:
        try:
            await self._refresh()
        except Exception:
            self._state.status = dict.fromkeys(self._pins, "changed")  # fail closed until the next good refresh

    async def _refresh(self) -> None:
        session = self._state.session
        if session is None:
            raise ToolError("tool_failed")
        async with self._lock:
            found: dict[str, Any] = {}
            cursor: str | None = None
            for _ in range(_MAX_LIST_PAGES):
                page = await session.list_tools(cursor)
                for tool in page.tools:
                    if tool.name in self._pins:
                        found[tool.name] = tool.inputSchema
                cursor = page.nextCursor
                if not cursor:
                    break
            status: dict[str, str] = {}
            for name, pin in self._pins.items():
                if name not in found:
                    status[name] = "missing"
                elif _normalized_schema_sha256(found[name]) != _normalized_schema_sha256(pin.input_schema):
                    status[name] = "changed"
                else:
                    status[name] = "ok"
            for name, value in status.items():
                if value == "changed" and self._state.status.get(name) != "changed":
                    _LOG.warning("mcp tool schema no longer matches its pin: source=%s tool=%s", self.source_id, name)
            self._state.status = status

    def list_tools(self) -> tuple[ToolDescriptor, ...]:
        """Operator-pinned descriptors (never server text) for tools whose server schema matches the pin."""
        return tuple(pin for name, pin in self._pins.items() if self._state.status.get(name) == "ok")

    async def call(
        self,
        scope: Scope,
        actor: str,
        name: str,
        args: Mapping[str, Any],
        *,
        approval_id: str | None = None,
    ) -> ToolResult:
        pin = self._pins.get(name) if isinstance(name, str) else None
        if pin is None:
            raise ToolError("tool_not_allowed")
        if scope != self.scope:
            raise ToolError("tool_scope_mismatch")
        if self._state.session is None:
            raise ToolError("tool_failed")
        try:
            async with asyncio.timeout(self._config.read_timeout_s):
                await self._refresh()
        except TimeoutError:
            raise ToolError("tool_timeout") from None
        except ToolError:
            raise
        except Exception:
            raise ToolError("tool_failed") from None
        state = self._state.status.get(name)
        if state == "changed":
            raise ToolError("tool_schema_changed")
        if state != "ok":
            raise ToolError("tool_not_allowed")

        async def invoke(checked: Mapping[str, Any]) -> str:
            session = self._state.session
            if session is None:
                raise ToolError("tool_failed")
            result = await session.call_tool(
                name, dict(checked), read_timeout_seconds=timedelta(seconds=pin.timeout_s + 1)
            )
            if result.isError:
                raise ToolError("tool_failed")
            texts = [block.text for block in result.content if isinstance(block, types.TextContent)]
            dropped = len(result.content) - len(texts)
            if dropped:
                _LOG.warning("mcp non-text content dropped: source=%s tool=%s count=%d", self.source_id, name, dropped)
            return "\n".join(texts)

        return await guard_call(
            source_id=self.source_id,
            source_scope=self.scope,
            call_scope=scope,
            actor=actor,
            descriptor=pin,
            args=args,
            invoke=invoke,
            approvals=self._approvals,
            approval_id=approval_id,
            now=self._clock,
        )
