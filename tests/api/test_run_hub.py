import asyncio
import logging

import pytest
from rag_foundry_answering.events import DeltaEvent, EvidenceEvent, StageEvent
from rag_foundry_api.run_hub import RunHub
from rag_foundry_contracts.runs import Evidence, RunRequest, RunResponse
from rag_foundry_contracts.source import Precision, SourceAnchor, SourceRef, TextRange
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.errors import RunError
from rag_foundry_domain.testing import make_scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

SCOPE = make_scope()
REQUEST = RunRequest(question="secret question", technique_id="R01")


def _anchor():
    return SourceAnchor(
        anchor_id="anchor-1",
        source=SourceRef(
            provider_namespace="test", document_id="doc", document_version_id="version", extraction_view_id="view"
        ),
        block_id="b00000",
        text_range=TextRange(start=0, end=4),
        exact="fact",
        precision=Precision.EXACT_TEXT,
    )


def _evidence():
    return Evidence(marker="S1", rank=1, score=1.0, used=False, anchors=(_anchor(),))


def _response(run_id, answer="an answer"):
    return RunResponse(
        run_id=run_id,
        status="ungrounded",
        answer=answer,
        pins={
            "technique_id": "R01",
            "technique_version": "1.0.0",
            "index_version_id": None,
            "embedding_key": None,
            "chat_profile_id": "local-chat",
            "chat_provider": "ollama",
            "chat_model": "gemma4:e4b",
            "prompt_template": "ungrounded-v1",
            "min_score": None,
            "k": None,
        },
        usage={"model_calls": 1, "input_tokens": 1, "output_tokens": 1, "estimated_cost_usd": "0"},
    )


class Slot:
    def __init__(self, runner):
        self.runner, self.released = runner, False

    def release(self):
        if not self.released:
            self.released = True
            self.runner.active -= 1


class StubRunner:
    """Satisfies the hub's runner protocol; the script drives each run."""

    def __init__(self, script=None, *, max_concurrent=4, precheck_error=None):
        self.script = script or self.default
        self.max_concurrent, self.active, self.precheck_error = max_concurrent, 0, precheck_error
        self.go = asyncio.Event()
        self.started = asyncio.Event()

    async def default(self, sink, run_id):
        await sink(StageEvent("retrieving"))
        await sink(EvidenceEvent((_evidence(),)))
        await sink(StageEvent("generating"))
        await sink(DeltaEvent("an "))
        await sink(DeltaEvent("answer"))
        await sink(StageEvent("checking_citations"))
        return _response(run_id)

    async def precheck(self, scope, request, *, actor=None):
        if self.precheck_error:
            raise self.precheck_error

    def reserve(self):
        if self.active >= self.max_concurrent:
            raise RunError("too_many_runs")
        self.active += 1
        return Slot(self)

    async def run(self, scope, request, *, sink=None, run_id=None, slot=None, actor=None):
        try:
            return await self.script(sink, run_id)
        finally:
            slot.release()


def _hub(runner=None, uow=None, **kwargs):
    uow = uow or InMemoryUnitOfWorkFactory()
    kwargs.setdefault("grace_s", 60)
    return RunHub(uow, runner or StubRunner(), **kwargs), uow


async def _collect(stream):
    return [event async for event in stream]


async def _stored(uow, run_id, scope=SCOPE):
    return await uow.run_events.list_after(scope, run_id, 0, 500)


def _gated(runner):
    """A script that emits two events, waits for runner.go, then completes."""

    async def script(sink, run_id):
        await sink(StageEvent("retrieving"))
        await sink(DeltaEvent("part"))
        runner.started.set()
        await runner.go.wait()
        await sink(StageEvent("generating"))
        return _response(run_id)

    return script


def test_full_run_numbers_events_and_persists_all_but_deltas():
    async def main():
        hub, uow = _hub(grace_s=0)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        events = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert [e.seq for e in events] == list(range(1, len(events) + 1))
        assert [e.type.value for e in events] == [
            "run_started", "stage", "evidence", "stage", "answer_delta", "answer_delta", "stage", "run_completed",
        ]  # fmt: skip
        stored = await _stored(uow, run_id)
        assert [s.type for s in stored] == [e.type.value for e in events if e.type.value != "answer_delta"]
        assert [s.seq for s in stored] == [1, 2, 3, 4, 7, 8]

    asyncio.run(main())


def test_subscribe_right_after_start_sees_run_started_once_and_all_later_events():
    async def main():
        runner = StubRunner()
        runner.script = _gated(runner)
        hub, _ = _hub(runner)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        stream = await hub.subscribe(SCOPE, run_id, 0)  # before the task produced anything
        runner.go.set()
        events = await _collect(stream)
        assert [e.seq for e in events] == list(range(1, 6))
        assert [e.type.value for e in events].count("run_started") == 1
        assert events[-1].type.value == "run_completed"

    asyncio.run(main())


def test_race_with_append_that_yields_before_committing():
    class SlowEvents:
        def __init__(self, inner):
            self.inner = inner

        async def append(self, event):
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            await self.inner.append(event)

        def __getattr__(self, name):
            return getattr(self.inner, name)

    async def main():
        uow = InMemoryUnitOfWorkFactory()
        uow.run_events = SlowEvents(uow.run_events)
        runner = StubRunner()
        runner.script = _gated(runner)
        hub, _ = _hub(runner, uow)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        stream = await hub.subscribe(SCOPE, run_id, 0)
        await runner.started.wait()
        late = await hub.subscribe(SCOPE, run_id, 0)
        runner.go.set()
        for events in (await _collect(stream), await _collect(late)):
            assert [e.seq for e in events] == list(range(1, 6))

    asyncio.run(main())


def test_mid_run_subscribe_gets_exactly_later_events_then_store_after_grace():
    async def main():
        runner = StubRunner()
        runner.script = _gated(runner)
        hub, uow = _hub(runner, grace_s=0)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        await runner.started.wait()  # seqs so far: 1 started, 2 stage, 3 delta
        stream = await hub.subscribe(SCOPE, run_id, 2)
        runner.go.set()
        events = await _collect(stream)
        assert [e.seq for e in events] == [3, 4, 5]
        assert events[0].type.value == "answer_delta" and events[0].data.text == "part"
        await asyncio.sleep(0.01)  # grace elapsed: live state dropped
        assert not hub._live
        replay = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert [e.seq for e in replay] == [1, 2, 4, 5]  # no delta text after grace
        assert replay[-1].data.response == _response(run_id)

    asyncio.run(main())


def test_cancel_while_generating_releases_slot_and_is_idempotent():
    async def main():
        runner = StubRunner()
        runner.script = _gated(runner)
        hub, uow = _hub(runner)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        await runner.started.wait()
        assert runner.active == 1
        stream = await hub.subscribe(SCOPE, run_id, 0)
        assert await hub.cancel(SCOPE, run_id) == "run_cancelled"
        assert runner.active == 0
        events = await _collect(stream)
        assert events[-1].type.value == "run_cancelled"
        assert await hub.cancel(SCOPE, run_id) == "run_cancelled"
        assert [s.type for s in await _stored(uow, run_id)].count("run_cancelled") == 1

    asyncio.run(main())


def test_cancel_after_completion_is_a_noop():
    async def main():
        hub, uow = _hub(grace_s=0)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        await _collect(await hub.subscribe(SCOPE, run_id, 0))
        before = len(await _stored(uow, run_id))
        assert await hub.cancel(SCOPE, run_id) == "run_completed"
        await asyncio.sleep(0.01)
        assert await hub.cancel(SCOPE, run_id) == "run_completed"  # also after the live state is gone
        assert len(await _stored(uow, run_id)) == before

    asyncio.run(main())


def test_cancel_before_task_starts_releases_slot():
    async def main():
        runner = StubRunner()
        hub, _ = _hub(runner)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        assert runner.active == 1
        assert await hub.cancel(SCOPE, run_id) == "run_cancelled"  # the task never ran
        assert runner.active == 0

    asyncio.run(main())


def test_task_failing_before_runner_run_starts_releases_slot():
    async def main():
        runner = StubRunner()

        async def run(scope, request, *, sink=None, run_id=None, slot=None, actor=None):
            raise RunError("stream_incomplete")  # fails without ever releasing the slot itself

        runner.run = run
        hub, _ = _hub(runner)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        events = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert events[-1].type.value == "run_failed" and events[-1].data.code == "stream_incomplete"
        await asyncio.sleep(0)
        assert runner.active == 0

    asyncio.run(main())


@pytest.mark.parametrize("code", ["run_timeout", "non_local_model", "abstention_threshold_unset"])
def test_run_error_code_surfaces_as_run_failed(code):
    async def main():
        async def script(sink, run_id):
            raise RunError(code)

        hub, uow = _hub(StubRunner(script))
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        events = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        last = events[-1]
        assert last.type.value == "run_failed" and last.data.code == code
        assert last.data.retryable is (code == "run_timeout")
        assert [s.type for s in await _stored(uow, run_id)] == ["run_started", "run_failed"]

    asyncio.run(main())


def test_unknown_exception_maps_to_run_error_without_text(caplog):
    async def main():
        async def script(sink, run_id):
            raise ValueError("secret text")

        caplog.set_level(logging.DEBUG)
        hub, uow = _hub(StubRunner(script))
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        events = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert events[-1].data.code == "run_error"
        dumped = " ".join(s.data_json for s in await _stored(uow, run_id)) + caplog.text
        assert "secret" not in dumped
        assert "secret question" not in dumped

    asyncio.run(main())


def test_precheck_error_takes_no_slot_and_persists_nothing():
    async def main():
        runner = StubRunner(precheck_error=RunError("unsupported_technique"))
        hub, uow = _hub(runner)
        with pytest.raises(RunError) as info:
            await hub.start(SCOPE, REQUEST, actor="u1")
        assert info.value.code == "unsupported_technique"
        assert runner.active == 0 and not hub._live
        assert uow.run_events._events == {}

    asyncio.run(main())


def test_too_many_runs_when_slots_are_full():
    async def main():
        runner = StubRunner(max_concurrent=1)
        runner.script = _gated(runner)
        hub, uow = _hub(runner)
        first = await hub.start(SCOPE, REQUEST, actor="u1")
        with pytest.raises(RunError) as info:
            await hub.start(SCOPE, REQUEST, actor="u1")
        assert info.value.code == "too_many_runs"
        assert len(uow.run_events._events) == 1
        runner.go.set()
        await _collect(await hub.subscribe(SCOPE, first, 0))

    asyncio.run(main())


def test_persist_failure_on_run_started_releases_slot_and_drops_live_state():
    class Broken:
        async def append(self, event):
            raise RuntimeError("db down")

    async def main():
        uow = InMemoryUnitOfWorkFactory(run_events=Broken())
        runner = StubRunner()
        hub, _ = _hub(runner, uow)
        with pytest.raises(RuntimeError):
            await hub.start(SCOPE, REQUEST, actor="u1")
        assert runner.active == 0 and not hub._live

    asyncio.run(main())


def test_unknown_and_other_scope_runs_are_not_found_for_subscribe_and_cancel():
    async def main():
        runner = StubRunner()
        runner.script = _gated(runner)
        hub, _ = _hub(runner, grace_s=0)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        other = make_scope()
        errors = []
        for scope, rid in ((other, run_id), (SCOPE, "no-such-run")):
            for call in (hub.subscribe, hub.cancel):
                with pytest.raises(NotFoundError) as info:
                    await (call(scope, rid, 0) if call == hub.subscribe else call(scope, rid))
                errors.append((info.value.code, str(info.value)))
        assert len(set(errors)) == 1
        runner.go.set()
        await _collect(await hub.subscribe(SCOPE, run_id, 0))
        await asyncio.sleep(0.01)  # live dropped: the store path must say the same
        with pytest.raises(NotFoundError):
            await hub.subscribe(other, run_id, 0)

    asyncio.run(main())


def test_interrupted_run_gets_one_run_interrupted_with_two_readers():
    async def main():
        uow = InMemoryUnitOfWorkFactory()
        first, _ = _hub(uow=uow)
        # a run that was live in a previous process: run_started persisted, no terminal event
        run_id = "run-from-before"
        from datetime import UTC, datetime

        from rag_foundry_domain.run_events import StoredRunEvent

        async with uow() as tx:
            await tx.run_events.append(StoredRunEvent(SCOPE, run_id, 1, "run_started", datetime.now(UTC), "{}"))
            await tx.commit()
        a, b = await asyncio.gather(first.subscribe(SCOPE, run_id, 0), first.subscribe(SCOPE, run_id, 0))
        for stream in (a, b):
            events = await _collect(stream)
            assert [e.type.value for e in events] == ["run_started", "run_failed"]
            assert events[-1].data.code == "run_interrupted"
        assert [s.type for s in await _stored(uow, run_id)] == ["run_started", "run_failed"]

    asyncio.run(main())


def test_oversize_response_becomes_event_too_large():
    async def main():
        async def script(sink, run_id):
            return _response(run_id, answer="x" * (300 * 1024))

        hub, uow = _hub(StubRunner(script))
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        events = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert events[-1].type.value == "run_failed" and events[-1].data.code == "event_too_large"
        assert [s.type for s in await _stored(uow, run_id)] == ["run_started", "run_failed"]

    asyncio.run(main())


def test_slow_subscriber_is_closed_without_terminal_and_resumes_by_seq():
    async def main():
        runner = StubRunner()

        async def script(sink, run_id):
            for _ in range(400):
                await sink(DeltaEvent("d"))
            await sink(StageEvent("generating"))
            return _response(run_id)

        runner.script = script
        hub, _ = _hub(runner, delta_buffer=10)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        stream = await hub.subscribe(SCOPE, run_id, 0)  # not read while the run produces events
        await asyncio.sleep(0.05)
        events = await _collect(stream)
        assert events and not events[-1].is_terminal
        resumed = await _collect(await hub.subscribe(SCOPE, run_id, events[-1].seq))
        assert resumed[-1].type.value == "run_completed"
        seqs = [e.seq for e in resumed]
        assert seqs == sorted(set(seqs)) and all(s > events[-1].seq for s in seqs)

    asyncio.run(main())


def test_subscribe_after_terminal_seq_within_grace_ends():
    async def main():
        hub, _ = _hub(grace_s=60)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        events = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert hub._live  # still within grace
        stream = await hub.subscribe(SCOPE, run_id, events[-1].seq)
        assert await asyncio.wait_for(_collect(stream), 1) == []

    asyncio.run(main())


def test_oversize_event_stops_the_run_and_frees_the_slot():
    async def main():
        runner = StubRunner()
        steps = []

        async def script(sink, run_id):
            big = _evidence().model_copy(update={"anchors": (_anchor(),) * 1500})
            await sink(EvidenceEvent((big,)))
            steps.append("after")
            await sink(StageEvent("generating"))
            return _response(run_id)

        runner.script = script
        hub, uow = _hub(runner)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        events = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert events[-1].data.code == "event_too_large"
        live = hub._live[next(iter(hub._live))]
        await asyncio.wait({live.task})
        assert steps == [] and runner.active == 0
        assert [s.type for s in await _stored(uow, run_id)] == ["run_started", "run_failed"]

    asyncio.run(main())


def test_cancel_during_inflight_append_yields_one_terminal_and_contiguous_seqs():
    class SlowEvents:
        def __init__(self, inner):
            self.inner, self.slow = inner, asyncio.Event()

        async def append(self, event):
            if event.type == "stage":
                self.slow.set()
                for _ in range(5):
                    await asyncio.sleep(0)
            await self.inner.append(event)

        def __getattr__(self, name):
            return getattr(self.inner, name)

    async def main():
        uow = InMemoryUnitOfWorkFactory()
        events = SlowEvents(uow.run_events)
        uow.run_events = events
        runner = StubRunner()
        runner.script = _gated(runner)
        hub, _ = _hub(runner, uow)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        await events.slow.wait()  # the stage append is suspended
        assert await hub.cancel(SCOPE, run_id) == "run_cancelled"
        stored = await _stored(uow, run_id)
        assert [s.type for s in stored].count("run_cancelled") == 1
        assert [s.type for s in stored if s.type in ("run_completed", "run_failed")] == []
        assert [s.seq for s in stored] == list(range(1, len(stored) + 1))
        assert runner.active == 0

    asyncio.run(main())


def test_failed_terminal_persist_ends_live_state_and_later_read_is_interrupted():
    class Broken:
        def __init__(self, inner):
            self.inner = inner

        async def append(self, event):
            if event.type == "run_failed":
                raise RuntimeError("db down")
            await self.inner.append(event)

        def __getattr__(self, name):
            return getattr(self.inner, name)

    async def main():
        uow = InMemoryUnitOfWorkFactory()
        uow.run_events = Broken(uow.run_events)

        async def script(sink, run_id):
            await asyncio.sleep(0)
            raise ValueError("boom")

        hub, _ = _hub(StubRunner(script), uow, grace_s=0)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        stream = await hub.subscribe(SCOPE, run_id, 0)
        events = await asyncio.wait_for(_collect(stream), 1)  # woken, not hanging
        assert not events[-1].is_terminal
        await asyncio.sleep(0.01)
        assert not hub._live
        uow.run_events = uow.run_events.inner  # the store works again
        replay = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert replay[-1].data.code == "run_interrupted"

    asyncio.run(main())


class _FailingTypes:
    def __init__(self, inner, types):
        self.inner, self.types = inner, types

    async def append(self, event):
        if event.type in self.types:
            raise RuntimeError("db down")
        await self.inner.append(event)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_failed_cancel_persist_wakes_subscribers_and_drops_live_state():
    async def main():
        uow = InMemoryUnitOfWorkFactory()
        inner = uow.run_events
        uow.run_events = _FailingTypes(inner, {"run_cancelled"})
        runner = StubRunner()
        runner.script = _gated(runner)
        hub, _ = _hub(runner, uow, grace_s=0)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        await runner.started.wait()
        stream = await hub.subscribe(SCOPE, run_id, 0)
        with pytest.raises(RuntimeError):
            await hub.cancel(SCOPE, run_id)
        events = await asyncio.wait_for(_collect(stream), 1)
        assert not events[-1].is_terminal
        await asyncio.sleep(0.01)
        assert not hub._live
        uow.run_events = inner
        replay = await _collect(await hub.subscribe(SCOPE, run_id, 0))
        assert replay[-1].data.code == "run_interrupted"

    asyncio.run(main())


def test_runner_that_swallows_cancellation_stops_at_next_sink_call():
    async def main():
        runner = StubRunner()
        later = []

        async def script(sink, run_id):
            await sink(StageEvent("retrieving"))
            runner.started.set()
            try:
                await runner.go.wait()
            except asyncio.CancelledError:
                pass  # swallowed
            await sink(StageEvent("generating"))
            later.append("ran")
            return _response(run_id)

        runner.script = script
        hub, _ = _hub(runner)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        await runner.started.wait()
        assert await asyncio.wait_for(hub.cancel(SCOPE, run_id), 1) == "run_cancelled"
        assert later == [] and runner.active == 0

    asyncio.run(main())


def test_cancel_of_ended_run_does_not_hide_the_failure():
    async def main():
        uow = InMemoryUnitOfWorkFactory()
        inner = uow.run_events
        uow.run_events = _FailingTypes(inner, {"run_failed"})

        async def script(sink, run_id):
            raise ValueError("boom")

        hub, _ = _hub(StubRunner(script), uow, grace_s=60)
        run_id = await hub.start(SCOPE, REQUEST, actor="u1")
        live = next(iter(hub._live.values()))
        await asyncio.wait({live.task})
        assert live.ended
        uow.run_events = inner
        assert await hub.cancel(SCOPE, run_id) == "run_failed"
        stored = await _stored(uow, run_id)
        assert [s.type for s in stored] == ["run_started", "run_failed"]
        assert "run_interrupted" in stored[-1].data_json

    asyncio.run(main())
