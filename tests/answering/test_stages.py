import asyncio
from decimal import Decimal

import pytest
from rag_foundry_answering.stages import StageRecorder
from rag_foundry_providers.ledger import Usage


class FakeLedger:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def records(self):
        return tuple(self.rows)


class FakeClock:
    def __init__(self, *values):
        self.values = iter(values)

    def __call__(self):
        return next(self.values)


def usage(profile_id, input_tokens, output_tokens, cost):
    return Usage.model_construct(
        profile_id=profile_id,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        estimated_cost_usd=cost,
    )


def test_started_then_finished_with_exclusive_time_and_usage():
    async def main():
        ledger = FakeLedger()
        events = []

        async def emit(event):
            events.append(event)

        recorder = StageRecorder(emit, ledger, clock=FakeClock(0, 2, 6, 10))
        async with recorder.stage("retrieving") as parent:
            ledger.rows.append(usage("embed", 1, 2, Decimal("0.1")))
            async with recorder.stage("understanding") as child:
                child.items_found = 1
                ledger.rows.append(usage("embed", 10, 20, Decimal("0.2")))
            ledger.rows.append(usage("embed", 3, 4, Decimal("0.3")))
            parent.items_found = 4

        assert [(event.name, event.phase) for event in events] == [
            ("retrieving", "started"),
            ("understanding", "started"),
            ("understanding", "finished"),
            ("retrieving", "finished"),
        ]
        child_event, parent_event = events[2], events[3]
        assert child_event.elapsed_ms == 4000 and child_event.items_found == 1
        assert (child_event.input_tokens, child_event.output_tokens, child_event.cost_usd) == (
            10,
            20,
            Decimal("0.2"),
        )
        assert parent_event.elapsed_ms == 6000 and parent_event.items_found == 4
        assert (parent_event.input_tokens, parent_event.output_tokens, parent_event.cost_usd) == (
            4,
            6,
            Decimal("0.4"),
        )

    asyncio.run(main())


def test_unknown_cost_no_records_and_multiple_profiles():
    async def main():
        events = []
        ledger = FakeLedger()

        async def emit(event):
            events.append(event)

        recorder = StageRecorder(emit, ledger, clock=FakeClock(0, 1, 2, 3, 4, 5))
        async with recorder.stage("retrieving"):
            ledger.rows.append(usage("one", 2, 3, None))
        async with recorder.stage("picking"):
            pass
        async with recorder.stage("generating"):
            ledger.rows.extend([usage("one", 1, 1, Decimal("0.1")), usage("two", 2, 2, Decimal("0.2"))])

        finished = [event for event in events if event.phase == "finished"]
        assert finished[0].cost_usd is None
        assert finished[1].cost_usd == Decimal(0)
        assert finished[1].model_profile_id is None
        assert finished[1].input_tokens is None and finished[1].output_tokens is None
        assert finished[2].model_profile_id is None

    asyncio.run(main())


def test_exception_emits_failed_then_reraises():
    async def main():
        events = []

        async def emit(event):
            events.append(event)

        recorder = StageRecorder(emit, FakeLedger(), clock=FakeClock(0, 1))
        with pytest.raises(ValueError, match="failure"):
            async with recorder.stage("generating"):
                raise ValueError("failure")
        assert [event.phase for event in events] == ["started", "failed"]

    asyncio.run(main())


def test_cancelled_error_emits_no_failed_event():
    async def main():
        events = []

        async def emit(event):
            events.append(event)

        recorder = StageRecorder(emit, FakeLedger(), clock=FakeClock(0))
        with pytest.raises(asyncio.CancelledError):
            async with recorder.stage("generating"):
                raise asyncio.CancelledError
        assert [event.phase for event in events] == ["started"]

    asyncio.run(main())


def test_sink_none_emits_nothing_but_keeps_records():
    async def main():
        ledger = FakeLedger()
        recorder = StageRecorder(None, ledger, clock=FakeClock(0, 1, 2, 3))
        ledger.rows.append(usage("early", 9, 9, Decimal("0.9")))
        async with recorder.stage("retrieving") as handle:
            handle.items_found = 1
            ledger.rows.append(usage("embed", 1, 2, Decimal("0.1")))
        async with recorder.stage("generating"):
            ledger.rows.append(usage("chat", 3, 4, Decimal("0.2")))
        ledger.rows.append(usage("late", 5, 5, None))
        summaries = recorder.summaries()
        assert [(item.name, item.phase) for item in summaries] == [
            ("retrieving", "finished"),
            ("generating", "finished"),
        ]
        assert [r.profile_id for r in summaries[0].records] == ["embed"]
        assert [r.profile_id for r in summaries[1].records] == ["chat"]
        assert [r.profile_id for r in recorder.unclaimed()] == ["early", "late"]

    asyncio.run(main())


def test_failed_stage_keeps_records_and_nested_not_double_counted():
    async def main():
        ledger = FakeLedger()
        recorder = StageRecorder(None, ledger, clock=FakeClock(0, 1, 2, 3))
        with pytest.raises(ValueError):
            async with recorder.stage("retrieving"):
                async with recorder.stage("understanding"):
                    ledger.rows.append(usage("a", 1, 1, Decimal("0.1")))
                ledger.rows.append(usage("b", 1, 1, Decimal("0.1")))
                raise ValueError("x")
        got = [(s.name, s.phase, [r.profile_id for r in s.records]) for s in recorder.summaries()]
        assert got == [("understanding", "finished", ["a"]), ("retrieving", "failed", ["b"])]
        assert recorder.unclaimed() == ()

    asyncio.run(main())
