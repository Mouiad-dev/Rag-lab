"""Streamed run routes: start (202), SSE events with replay, cancel (ADR-0029 D1-D3).

Single process only: with ``WEB_CONCURRENCY`` > 1 all three routes answer 503 ``streamed_runs_single_process``.
Scope comes from the auth context; an unknown run and a run of another project give the identical 404.
Logs carry run IDs and codes only; question text, exception text and nonces never appear in events or logs.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextlib import aclosing
from typing import Annotated, Any, Literal

import anyio
from fastapi import Depends, FastAPI, Header, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict
from rag_foundry_contracts.run_events import RunEvent
from rag_foundry_contracts.runs import RunRequest

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import RunHubDep
from rag_foundry_api.errors import api_error

logger = logging.getLogger(__name__)

_MAX_SEQ = 2**63 - 1
_SEQ = re.compile(r"[0-9]{1,19}")


class StartedRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str


class CancelledRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    status: Literal["run_cancelled", "run_completed", "run_failed"]


def _web_concurrency() -> int:
    raw = os.environ.get("WEB_CONCURRENCY", "").strip()
    try:
        return int(raw) if raw else 1
    except ValueError:
        return 1


def warn_if_multi_process() -> None:
    """One startup warning; no environment values are logged."""
    if _web_concurrency() > 1:
        logger.warning("streamed_runs_single_process: stream routes refuse requests while WEB_CONCURRENCY > 1")


def _require_single_process() -> None:
    if _web_concurrency() > 1:
        raise api_error(503, "streamed_runs_single_process", "streamed runs need a single API process")


def _require_hub(hub: RunHubDep):
    if hub is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return hub


_Message = MutableMapping[str, Any]


class SseDisconnectGuard:
    """Pure ASGI guard: a client leaving mid-frame must not log a traceback.

    FastAPI's SSE keepalive task raises BrokenResourceError inside an ExceptionGroup when the client is gone while
    a frame is pending. Only an all-disconnect group after the response started is swallowed; anything else
    propagates unchanged.
    """

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: MutableMapping[str, Any], receive: Callable, send: Callable) -> None:
        path = scope.get("path", "")
        if (
            scope["type"] != "http"
            or scope.get("method") != "GET"
            or "/runs/" not in path
            or not path.endswith("/events")
        ):
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: _Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except BaseExceptionGroup as group:
            if not started:
                raise
            _, rest = group.split((anyio.BrokenResourceError, anyio.ClosedResourceError))
            if rest is not None:
                raise
            logger.info("run_stream client_disconnected")


def _parse_seq(raw: str) -> int:
    if not _SEQ.fullmatch(raw) or int(raw) > _MAX_SEQ:
        raise api_error(422, "invalid_last_event_id", "invalid last event id")
    return int(raw)


async def start_run(project_id: str, body: RunRequest, auth: Auth, hub: RunHubDep) -> StartedRun:
    scope = auth.scope_for(project_id)
    live_hub = _require_hub(hub)
    # The hub runs the precheck first: request errors return 4xx here, before the 202.
    return StartedRun(run_id=await live_hub.start(scope, body, actor=auth.actor_id))


async def _open_stream(
    project_id: str,
    run_id: str,
    auth: Auth,
    hub: RunHubDep,
    after: Annotated[str | None, Query(description="Resume after this seq; Last-Event-ID wins.")] = None,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> AsyncIterator[RunEvent]:
    """Dependency, so the scoped lookup (404) happens before the SSE response starts."""
    scope = auth.scope_for(project_id)
    live_hub = _require_hub(hub)
    raw = last_event_id if last_event_id is not None else after
    after_seq = _parse_seq(raw) if raw is not None else 0
    return await live_hub.subscribe(scope, run_id, after_seq)


async def stream_events(
    stream: Annotated[AsyncIterator[RunEvent], Depends(_open_stream)],
) -> AsyncIterator[RunEvent]:
    """Server-sent events of one run: replay after ``Last-Event-ID`` (or ``?after=``), then live events.

    Each frame has ``id`` = seq, ``event`` = the event type and ``data`` = the ``RunEvent`` JSON; a ping
    comment follows every 15 seconds of silence. ``answer_delta`` events are never stored, so a replay after
    the live grace window has seq gaps and no draft text. A terminal event ends the stream. A client
    disconnect does not cancel the run.

    A stream that ends WITHOUT a terminal event (a slow reader whose subscriber queue overflowed) is not a
    failure: the client reconnects with ``Last-Event-ID`` set to the last seq it received.
    """
    async with aclosing(stream):  # type: ignore[type-var]
        async for event in stream:
            yield ServerSentEvent(data=event, event=event.type.value, id=str(event.seq))  # type: ignore[misc]


async def cancel_run(project_id: str, run_id: str, auth: Auth, hub: RunHubDep) -> CancelledRun:
    scope = auth.scope_for(project_id)
    live_hub = _require_hub(hub)
    status = await live_hub.cancel(scope, run_id)
    return CancelledRun(run_id=run_id, status=status)  # type: ignore[arg-type]


def register_run_stream_routes(app: FastAPI) -> None:
    base = "/api/v1/projects/{project_id}/runs"
    guard = [Depends(_require_single_process)]
    app.add_api_route(
        base + ":stream", start_run, methods=["POST"], status_code=202, response_model=StartedRun, dependencies=guard
    )
    app.add_api_route(
        base + "/{run_id}/events",
        stream_events,
        methods=["GET"],
        response_class=EventSourceResponse,
        dependencies=guard,
    )
    app.add_api_route(
        base + "/{run_id}/cancel", cancel_run, methods=["POST"], response_model=CancelledRun, dependencies=guard
    )
