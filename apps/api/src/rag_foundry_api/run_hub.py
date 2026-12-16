"""In-process run hub: start, replay, live fan-out and cancel for streamed runs (ADR-0029 D1, D4, D5, D7).

Single process only. A run is registered as live before ``run_started`` is persisted, so a subscriber that
arrives at any moment sees every event exactly once: persisted events and buffered deltas are read under the
run's lock and the subscriber is registered under that same lock. Logs carry run IDs, codes and counts only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from rag_foundry_answering.events import AnswerEvent, AnswerSink, DeltaEvent, EvidenceEvent, StageEvent
from rag_foundry_contracts.run_events import (
    MAX_DELTA_CHARS,
    MAX_EVENT_BYTES,
    RUN_EVENTS_CONTRACT_VERSION,
    RunEvent,
    RunEventType,
    decimal_string,
)
from rag_foundry_contracts.runs import RunRequest, RunResponse
from rag_foundry_domain import NotFoundError, Scope
from rag_foundry_domain.errors import RunEventError
from rag_foundry_domain.run_events import StoredRunEvent
from rag_foundry_domain.uow import UnitOfWorkFactory

_LOG = logging.getLogger(__name__)
_TERMINAL = frozenset({"run_completed", "run_failed", "run_cancelled"})
_CODE = re.compile(r"^[a-z_]{1,64}$")
_RETRYABLE = frozenset({"run_timeout"})
_PAGE = 500
_QUEUE_MAX = 256


class RunSlotLike(Protocol):
    def release(self) -> None: ...


class HubRunner(Protocol):
    """Satisfied by `LocalRunner`. Any gated tool source built for a run must use the `actor` it receives."""

    async def precheck(self, scope: Scope, request: RunRequest, *, actor: str | None = None) -> None: ...

    def reserve(self) -> Any: ...

    async def run(
        self,
        scope: Scope,
        request: RunRequest,
        *,
        sink: AnswerSink | None = None,
        run_id: str | None = None,
        slot: Any = None,
        actor: str | None = None,
    ) -> RunResponse: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return str(uuid.uuid4())


@dataclass(eq=False)
class _Stopped(BaseException):
    """Raised inside the sink once the run already has a terminal event; never swallowed by `except Exception`."""


@dataclass(eq=False)
class _Subscriber:
    queue: asyncio.Queue[RunEvent | None] = field(default_factory=lambda: asyncio.Queue(_QUEUE_MAX))
    closed: bool = False


@dataclass(eq=False)
class _Live:
    scope: Scope
    run_id: str
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    seq: int = 0
    terminal: RunEvent | None = None
    cancelling: bool = False
    cancel_done: asyncio.Event = field(default_factory=asyncio.Event)
    ended: bool = False  # the task ended without a recorded terminal event
    deltas: OrderedDict[int, RunEvent] = field(default_factory=OrderedDict)
    subscribers: set[_Subscriber] = field(default_factory=set)
    task: asyncio.Task[None] | None = None
    slot: RunSlotLike | None = None
    actor: str | None = field(default=None, repr=False)  # never logged or emitted


def _key(scope: Scope, run_id: str) -> tuple[str, str, str]:
    return (scope.tenant_id, scope.project_id, run_id)


def _to_event(stored: StoredRunEvent) -> RunEvent:
    return RunEvent.model_validate(
        {
            "contract_version": RUN_EVENTS_CONTRACT_VERSION,
            "run_id": stored.run_id,
            "seq": stored.seq,
            "at": stored.at,
            "type": stored.type,
            "data": json.loads(stored.data_json),
        }
    )


def _failure_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    return code if isinstance(code, str) and _CODE.fullmatch(code) else "run_error"


class RunHub:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        runner: HubRunner,
        *,
        delta_buffer: int = 2000,
        grace_s: float = 60,
        clock: Callable[[], datetime] = _utc_now,
        id_factory: Callable[[], str] = _new_id,
    ) -> None:
        self._uow, self._runner = uow, runner
        self._delta_buffer, self._grace_s = delta_buffer, grace_s
        self._clock, self._id_factory = clock, id_factory
        self._live: dict[tuple[str, str, str], _Live] = {}

    # ---- start -----------------------------------------------------------------------------------------

    async def start(self, scope: Scope, request: RunRequest, *, actor: str) -> str:
        if not isinstance(actor, str) or not actor:
            raise ValueError("actor_required")
        await self._runner.precheck(scope, request, actor=actor)
        slot = self._runner.reserve()
        key = None
        try:
            run_id = self._id_factory()
            key = _key(scope, run_id)
            live = _Live(scope, run_id, slot=slot, actor=actor)
            self._live[key] = live  # live BEFORE run_started is persisted
            await self._emit(live, "run_started", {})
            if live.terminal is not None or live.cancelling:  # cancelled while run_started was being persisted
                slot.release()
            else:
                live.task = asyncio.create_task(self._drive(live, request, slot))
                # The hub owns the slot until the task ends, also when it is cancelled before it ever started.
                live.task.add_done_callback(lambda _task: slot.release())
        except BaseException:
            slot.release()
            if key is not None:
                self._live.pop(key, None)
            raise
        _LOG.info("run_id=%s started", run_id)
        return run_id

    async def _drive(self, live: _Live, request: RunRequest, slot: Any) -> None:
        async def sink(event: AnswerEvent) -> None:
            await emit_mapped(event)
            if live.terminal is not None or live.cancelling:
                raise _Stopped  # failed (e.g. oversize) or cancelled: stop the run, free its slot

        async def emit_mapped(event: AnswerEvent) -> None:
            if isinstance(event, StageEvent):
                data = {"name": event.name}
                for key in (
                    "phase",
                    "elapsed_ms",
                    "items_found",
                    "items_kept",
                    "files",
                    "input_tokens",
                    "output_tokens",
                    "model_profile_id",
                ):
                    value = getattr(event, key)
                    if value is not None:
                        data[key] = value
                if event.cost_usd is not None:
                    data["cost_usd"] = decimal_string(event.cost_usd)
                await self._emit(live, "stage", data)
            elif isinstance(event, EvidenceEvent):
                for item in event.evidence:
                    await self._emit(live, "evidence", {"evidence": item.model_dump(mode="json")})
            elif isinstance(event, DeltaEvent):
                for i in range(0, len(event.text), MAX_DELTA_CHARS):
                    await self._emit(live, "answer_delta", {"text": event.text[i : i + MAX_DELTA_CHARS]})

        try:
            response = await self._runner.run(
                live.scope, request, sink=sink, run_id=live.run_id, slot=slot, actor=live.actor
            )
            await self._emit(live, "run_completed", {"response": response.model_dump(mode="json")})
        except asyncio.CancelledError:
            raise  # cancel() writes run_cancelled
        except _Stopped:
            pass
        except Exception as exc:
            code = _failure_code(exc)
            _LOG.info("run_id=%s failed code=%s", live.run_id, code)
            try:
                await self._emit(live, "run_failed", {"code": code, "retryable": code in _RETRYABLE})
            except Exception:
                _LOG.info("run_id=%s could not record run_failed code=%s", live.run_id, code)
        finally:
            if not live.cancelling and live.terminal is None:
                self._end_unrecorded(live)

    def _end_unrecorded(self, live: _Live) -> None:
        """No terminal event could be stored: end the live state; a later read reports run_interrupted."""
        live.ended = True
        for sub in tuple(live.subscribers):
            sub.closed = True
            try:
                sub.queue.put_nowait(None)  # wake a waiting reader (a full queue means it is not waiting)
            except asyncio.QueueFull:
                pass
        live.subscribers.clear()
        self._schedule_drop(live)

    # ---- emit ------------------------------------------------------------------------------------------

    async def _emit(self, live: _Live, type_: str, data: dict[str, Any]) -> None:
        async with live.lock:
            if live.terminal is not None or (live.cancelling and type_ != "run_cancelled"):
                return
            live.seq += 1
            event = self._build(live, live.seq, type_, data)
            if len(event.model_dump_json().encode("utf-8")) > MAX_EVENT_BYTES:
                _LOG.info("run_id=%s event_too_large type=%s", live.run_id, type_)
                event = self._build(live, live.seq, "run_failed", {"code": "event_too_large", "retryable": False})
            if event.type is RunEventType.ANSWER_DELTA:
                live.deltas[event.seq] = event
                while len(live.deltas) > self._delta_buffer:
                    live.deltas.popitem(last=False)
            else:
                await self._persist(live.scope, event)
            if event.type.value in _TERMINAL:
                live.terminal = event
                self._schedule_drop(live)
            self._deliver(live, event)

    def _build(self, live: _Live, seq: int, type_: str, data: dict[str, Any]) -> RunEvent:
        return RunEvent.model_validate(
            {
                "contract_version": RUN_EVENTS_CONTRACT_VERSION,
                "run_id": live.run_id,
                "seq": seq,
                "at": self._clock(),
                "type": type_,
                "data": data,
            }
        )

    async def _persist(self, scope: Scope, event: RunEvent) -> None:
        stored = StoredRunEvent(
            scope, event.run_id, event.seq, event.type.value, event.at, event.data.model_dump_json()
        )
        async with self._uow() as uow:
            await uow.run_events.append(stored)
            await uow.commit()

    @staticmethod
    def _deliver(live: _Live, event: RunEvent) -> None:
        for sub in tuple(live.subscribers):
            try:
                sub.queue.put_nowait(event)
            except asyncio.QueueFull:
                sub.closed = True  # slow subscriber: its stream ends; the client resumes by seq
                live.subscribers.discard(sub)
                _LOG.info("run_id=%s subscriber_overflow", live.run_id)

    def _schedule_drop(self, live: _Live) -> None:
        key = _key(live.scope, live.run_id)

        def drop() -> None:
            if self._live.get(key) is live:
                del self._live[key]

        asyncio.get_running_loop().call_later(self._grace_s, drop)

    # ---- subscribe -------------------------------------------------------------------------------------

    async def subscribe(self, scope: Scope, run_id: str, after_seq: int = 0) -> AsyncIterator[RunEvent]:
        """Scoped check now (NotFoundError for unknown and other-scope runs), then the replay-then-live stream."""
        live = self._live.get(_key(scope, run_id))
        if live is None:
            await self._settle_interrupted(scope, run_id)
            return self._replay(scope, run_id, after_seq)
        sub = _Subscriber()
        async with live.lock:
            merged: dict[int, RunEvent] = {}
            for stored in await self._read_after(scope, run_id, after_seq):
                merged[stored.seq] = _to_event(stored)
            for seq, event in live.deltas.items():
                if seq > after_seq:
                    merged[seq] = event
            if live.terminal is not None and live.terminal.seq > after_seq:
                merged[live.terminal.seq] = live.terminal
            backlog_only = live.terminal is not None or live.ended
            if not backlog_only:
                live.subscribers.add(sub)
        return self._live_stream(live, sub, [merged[seq] for seq in sorted(merged)], backlog_only)

    @staticmethod
    async def _live_stream(
        live: _Live, sub: _Subscriber, backlog: list[RunEvent], backlog_only: bool
    ) -> AsyncIterator[RunEvent]:
        try:
            for event in backlog:
                yield event
                if event.is_terminal:
                    return
            if backlog_only:
                return
            while True:
                if sub.queue.empty() and sub.closed:
                    return  # overflow: no terminal event; the client reconnects with Last-Event-ID
                event = await sub.queue.get()
                if event is None:
                    return
                yield event
                if event.is_terminal:
                    return
        finally:
            live.subscribers.discard(sub)

    async def _read_after(self, scope: Scope, run_id: str, after_seq: int) -> list[StoredRunEvent]:
        out: list[StoredRunEvent] = []
        async with self._uow(read_only=True) as uow:
            while True:
                page = await uow.run_events.list_after(scope, run_id, after_seq, _PAGE)
                out.extend(page)
                if len(page) < _PAGE:
                    return out
                after_seq = page[-1].seq

    async def _settle_interrupted(self, scope: Scope, run_id: str) -> StoredRunEvent:
        """Scoped lookup of a non-live run; append run_interrupted once when it never finished."""
        async with self._uow(read_only=True) as uow:
            last = await uow.run_events.last(scope, run_id)
        if last is None:
            raise NotFoundError
        if last.type in _TERMINAL:
            return last
        event = StoredRunEvent(
            scope,
            run_id,
            last.seq + 1,
            "run_failed",
            self._clock(),
            json.dumps({"code": "run_interrupted", "retryable": False}),
        )
        try:
            async with self._uow() as uow:
                await uow.run_events.append(event)
                await uow.commit()
            _LOG.info("run_id=%s interrupted", run_id)
            return event
        except RunEventError as error:
            if error.code != "seq_conflict":
                raise
            async with self._uow(read_only=True) as uow:  # a second reader wrote it first
                again = await uow.run_events.last(scope, run_id)
            return again or event

    async def _replay(self, scope: Scope, run_id: str, after_seq: int) -> AsyncIterator[RunEvent]:
        while True:
            async with self._uow(read_only=True) as uow:
                page = await uow.run_events.list_after(scope, run_id, after_seq, _PAGE)
            for stored in page:
                event = _to_event(stored)
                yield event
                if event.is_terminal:
                    return
            if len(page) < _PAGE:
                return
            after_seq = page[-1].seq

    # ---- cancel ----------------------------------------------------------------------------------------

    async def cancel(self, scope: Scope, run_id: str) -> str:
        """Idempotent. Returns the run's terminal event type (``run_cancelled`` when this call cancelled it)."""
        live = self._live.get(_key(scope, run_id))
        if live is None:
            return (await self._settle_interrupted(scope, run_id)).type
        async with live.lock:  # no append/commit is in flight while the task is cancelled
            first = live.terminal is None and not live.cancelling and not live.ended
            if first:
                live.cancelling = True
                if live.task is not None and not live.task.done():
                    live.task.cancel()
        if first:
            try:
                if live.task is not None:
                    await asyncio.wait({live.task})
                if live.slot is not None:
                    live.slot.release()
                await self._emit(live, "run_cancelled", {})
                _LOG.info("run_id=%s cancelled", run_id)
            finally:
                if live.terminal is None and not live.ended:
                    self._end_unrecorded(live)
                live.cancel_done.set()
        elif live.ended and live.terminal is None:
            return (await self._settle_interrupted(scope, run_id)).type
        elif live.cancelling:
            await live.cancel_done.wait()  # a concurrent cancel is finishing
        return live.terminal.type.value if live.terminal is not None else "run_failed"
