"""Timed stage events for streamed answer runs."""

from __future__ import annotations

import contextvars
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from rag_foundry_contracts.run_events import StageName
from rag_foundry_providers.ledger import UsageLedger
from rag_foundry_providers.ports import EmbeddingModel
from rag_foundry_providers.usage import Usage

from rag_foundry_answering.events import AnswerSink, StageEvent


@dataclass
class _Frame:
    name: StageName
    started_at: float
    usage_start: int
    parent: _Frame | None
    nested_wall_s: float = 0.0
    nested_usage: set[int] = field(default_factory=set)


@dataclass(frozen=True)
class StageUsage:
    name: StageName
    phase: Literal["finished", "failed"]
    records: tuple[Usage, ...]


@dataclass
class StageHandle:
    items_found: int | None = None
    items_kept: int | None = None
    files: int | None = None


class StageRecorder:
    """Measure stages and keep their usage records; emit events only when a sink is given."""

    def __init__(
        self,
        sink: AnswerSink | None,
        ledger: UsageLedger,
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._sink = sink
        self._ledger = ledger
        self._clock = clock
        self._summaries: list[StageUsage] = []
        self._claimed: set[int] = set()
        self._current: contextvars.ContextVar[_Frame | None] = contextvars.ContextVar(
            f"stage_recorder_{id(self)}", default=None
        )

    @asynccontextmanager
    async def stage(self, name: StageName) -> AsyncIterator[StageHandle]:
        parent = self._current.get()
        frame = _Frame(name, self._clock(), len(self._ledger.records()), parent)
        token = self._current.set(frame)
        handle = StageHandle()
        try:
            if self._sink is not None:
                await self._sink(StageEvent(name, phase="started"))
            try:
                yield handle
            except Exception:
                await self._finish(frame, handle, "failed")
                raise
            else:
                await self._finish(frame, handle, "finished")
        finally:
            self._current.reset(token)

    def summaries(self) -> tuple[StageUsage, ...]:
        return tuple(self._summaries)

    def unclaimed(self) -> tuple[Usage, ...]:
        return tuple(record for index, record in enumerate(self._ledger.records()) if index not in self._claimed)

    async def _finish(self, frame: _Frame, handle: StageHandle, phase: Literal["finished", "failed"]) -> None:
        ended_at = self._clock()
        records = self._ledger.records()
        usage_end = len(records)
        indices = set(range(frame.usage_start, usage_end)) - frame.nested_usage
        own_records = [records[index] for index in sorted(indices)]
        self._claimed.update(indices)
        self._summaries.append(StageUsage(frame.name, phase, tuple(own_records)))
        elapsed_ms = max(0, int((ended_at - frame.started_at - frame.nested_wall_s) * 1000))

        nested_end = usage_end
        if frame.parent is not None:
            frame.parent.nested_wall_s += ended_at - frame.started_at
            frame.parent.nested_usage.update(indices)
            frame.parent.nested_usage.update(frame.nested_usage)
            # Include all nested records, including any already excluded by this stage.
            frame.parent.nested_usage.update(range(frame.usage_start, nested_end))

        if self._sink is None:
            return
        profiles = {record.profile_id for record in own_records}
        cost = (
            None
            if any(record.estimated_cost_usd is None for record in own_records)
            else sum((record.estimated_cost_usd for record in own_records), Decimal(0))
        )
        await self._sink(
            StageEvent(
                frame.name,
                phase=phase,
                elapsed_ms=elapsed_ms,
                items_found=handle.items_found,
                items_kept=handle.items_kept,
                files=handle.files,
                input_tokens=sum(record.input_tokens for record in own_records) if own_records else None,
                output_tokens=sum(record.output_tokens for record in own_records) if own_records else None,
                model_profile_id=next(iter(profiles)) if len(profiles) == 1 else None,
                cost_usd=cost,
            )
        )


class StageTimedEmbedding:
    """Record query embedding as a child stage while passing document embeds through."""

    def __init__(self, model: EmbeddingModel, recorder: StageRecorder, stage: StageName = "understanding") -> None:
        self._model = model
        self._recorder = recorder
        self._stage = stage

    @property
    def profile(self):
        return self._model.profile

    async def embed(self, texts: Any, *, input_type: str = "query"):
        if input_type != "query":
            return await self._model.embed(texts, input_type=input_type)
        async with self._recorder.stage(self._stage):
            return await self._model.embed(texts, input_type=input_type)
