"""SSE replay of v1.2 stage metrics, and of runs stored before them (P11.3-03).

Helpers are imported from ``tests.api.test_run_stream`` (rootdir namespace import, as other tests do for
``tests.chunking`` and ``tests.indexing``).
"""

import asyncio
import json
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from rag_foundry_answering.events import DeltaEvent, StageEvent
from rag_foundry_contracts.run_events import RUN_EVENTS_CONTRACT_VERSION, RunEvent, StageData
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.run_events import StoredRunEvent

from tests.api.test_run_stream import (
    RUNS,
    START,
    Conn,
    StubRunner,
    _app,
    _response,
    _seqs,
    _stub_hub,
    call,
    read_events,
)

FIXTURE = Path(__file__).resolve().parents[2] / "packages/contracts/fixtures/run_events/stream.jsonl"
METRICS = (
    "phase",
    "elapsed_ms",
    "items_found",
    "items_kept",
    "files",
    "input_tokens",
    "output_tokens",
    "model_profile_id",
    "cost_usd",
)
BODY = {"question": "Q", "technique_id": "R01"}
# The SSE data carries every StageData field; an unset metric is JSON null.
GENERATING_FINISHED = dict.fromkeys(("name", *METRICS)) | {
    "name": "generating",
    "phase": "finished",
    "elapsed_ms": 90,
    "input_tokens": 100,
    "output_tokens": 20,
    "model_profile_id": "local-chat",
    "cost_usd": "0",
}

SCRIPT = [
    StageEvent("understanding", phase="started"),
    StageEvent(
        "understanding",
        phase="finished",
        elapsed_ms=8,
        input_tokens=12,
        model_profile_id="local-embedding",
        cost_usd=Decimal("0"),
    ),
    StageEvent("retrieving", phase="started"),
    StageEvent("retrieving", phase="finished", elapsed_ms=24, items_found=4, items_kept=2, cost_usd=Decimal("0")),
    StageEvent("picking", phase="started"),
    StageEvent("picking", phase="finished", elapsed_ms=3, items_found=2, items_kept=1, cost_usd=None),
    StageEvent("generating", phase="started"),
    DeltaEvent("draft"),
    StageEvent(
        "generating",
        phase="finished",
        elapsed_ms=90,
        input_tokens=100,
        output_tokens=20,
        model_profile_id="local-chat",
        cost_usd=Decimal("0"),
    ),
    StageEvent("checking_citations", phase="started"),
    StageEvent("checking_citations", phase="finished", elapsed_ms=2, files=1, cost_usd=Decimal("0")),
]


def _expected(event):
    data = {"name": event.name}
    for key in METRICS:
        value = getattr(event, key)
        data[key] = str(value) if key == "cost_usd" and value is not None else value
    return data


EXPECTED = [_expected(e) for e in SCRIPT if isinstance(e, StageEvent)]


def _runner():
    runner = StubRunner()

    async def script(sink, run_id):
        await runner.go.wait()
        for event in SCRIPT:
            await sink(event)
        return _response(run_id)

    runner.script = script
    return runner


def _stage_data(frames):
    return [f["json"]["data"] for f in frames if f["event"] == "stage"]


def _generating_started(frames):
    return next(
        f
        for f in frames
        if f["event"] == "stage"
        and (f["json"]["data"]["name"], f["json"]["data"]["phase"]) == ("generating", "started")
    )


async def _live_run(grace_s=60):
    runner = _runner()
    hub, uow, _ = _stub_hub(runner, grace_s=grace_s)
    app = _app(hub)
    run_id = (await call(app, "POST", START, json_body=BODY)).json["run_id"]
    conn = await Conn(app, "GET", f"{RUNS}/{run_id}/events").open()
    runner.go.set()
    return hub, app, run_id, await conn.frames()


def test_live_frames_carry_the_stage_values_unchanged():
    async def main():
        _hub, _app_, _run_id, frames = await _live_run()
        assert frames[-1]["event"] == "run_completed"
        assert {f["json"]["contract_version"] for f in frames} == {"1.2"} == {RUN_EVENTS_CONTRACT_VERSION}
        assert _stage_data(frames) == EXPECTED
        by_name = {(d["name"], d["phase"]): d for d in _stage_data(frames)}
        assert by_name[("retrieving", "finished")]["cost_usd"] == "0"  # a decimal string, not a number
        assert by_name[("picking", "finished")]["cost_usd"] is None  # unknown cost is JSON null, never "0"
        for frame in frames:
            RunEvent.model_validate(frame["json"])

    asyncio.run(main())


def test_last_event_id_between_started_and_finished_gets_the_finished_frame_once():
    async def main():
        _hub, app, run_id, full = await _live_run()
        started = _generating_started(full)
        _, tail = await read_events(app, run_id, last_event_id=started["id"])
        assert tail == full[full.index(started) + 1 :]  # within grace the delta is replayed too
        assert [f["event"] for f in tail][:2] == ["answer_delta", "stage"]
        assert tail[1]["json"]["data"] == GENERATING_FINISHED
        assert _seqs(tail) == list(range(int(started["id"]) + 1, int(full[-1]["id"]) + 1))  # no gap, no duplicate

    asyncio.run(main())


def test_replay_after_grace_returns_the_same_stage_data_as_the_live_stream():
    async def main():
        hub, app, run_id, live = await _live_run(grace_s=0)
        await asyncio.sleep(0.02)
        assert not hub._live  # only the store answers now
        _, replay = await read_events(app, run_id)
        assert _stage_data(replay) == _stage_data(live) == EXPECTED
        assert {f["json"]["contract_version"] for f in replay} == {"1.2"}
        assert "answer_delta" not in [f["event"] for f in replay] and replay[-1]["event"] == "run_completed"
        started = _generating_started(live)
        _, tail = await read_events(app, run_id, last_event_id=started["id"])
        assert tail[0]["json"]["data"] == GENERATING_FINISHED
        assert _seqs(tail)[0] == int(started["id"]) + 2  # the delta seq is a gap: it was never stored

    asyncio.run(main())


def _at(text):
    return datetime.fromisoformat(text)


def _fixture_rows():
    rows = []
    for line in FIXTURE.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event["type"] == "answer_delta":
            continue
        rows.append(
            StoredRunEvent(
                LOCAL_DEV_SCOPE, "run-1", event["seq"], event["type"], _at(event["at"]), json.dumps(event["data"])
            )
        )
    return rows


async def _seed(uow, rows):
    for row in rows:
        await uow.run_events.append(row)


def _error_shape(reply):
    error = dict(reply.json["error"])
    error.pop("request_id")
    return error


def test_runs_stored_with_v1_1_stage_rows_still_replay_and_parse():
    async def main():
        hub, uow, _ = _stub_hub()
        app = _app(hub)
        rows = _fixture_rows()
        assert [r.seq for r in rows] == [1, 2, 3, 4, 6, 7]
        await _seed(uow, rows)
        events = f"{RUNS}/run-1/events"

        for last_event_id, seqs in ((None, [1, 2, 3, 4, 6, 7]), ("2", [3, 4, 6, 7])):
            headers = None if last_event_id is None else {"Last-Event-ID": last_event_id}
            conn = await Conn(app, "GET", events, headers=headers).open()
            frames = await conn.frames()
            assert conn.status == 200 and _seqs(frames) == seqs
            parsed = [RunEvent.model_validate(f["json"]) for f in frames]
            assert [e.seq for e in parsed] == seqs and parsed[-1].is_terminal
            assert [f["event"] for f in frames].count("run_completed") == 1 and frames[-1]["event"] == "run_completed"
            assert {f["json"]["contract_version"] for f in frames} == {"1.2"}  # served under the current version
            stages = _stage_data(frames)
            assert stages  # both reads include stage frames
            for data in stages:
                stage = StageData.model_validate(data)
                assert all(getattr(stage, key) is None for key in METRICS)  # phase null, no metrics
                assert all(data.get(key) is None for key in METRICS)

        unknown = await call(app, "GET", f"{RUNS}/{uuid.uuid4()}/events")
        other = await call(app, "GET", f"/api/v1/projects/{uuid.uuid4()}/runs/run-1/events")
        assert (unknown.status, other.status) == (404, 404)
        assert _error_shape(other) == _error_shape(unknown)

    asyncio.run(main())


def test_stored_stage_row_with_a_v1_2_name_and_no_phase_fails_inside_the_stream_as_today():
    """Current behaviour, asserted not fixed: `_to_event` raises while the SSE response is already open (200)."""

    async def main():
        hub, uow, _ = _stub_hub()
        app = _app(hub)
        bad = StoredRunEvent(
            LOCAL_DEV_SCOPE, "run-1", 2, "stage", _at("2026-12-04T10:00:02Z"), json.dumps({"name": "picking"})
        )
        await _seed(uow, [*_fixture_rows()[:1], bad])
        conn = await Conn(app, "GET", f"{RUNS}/run-1/events").open()
        frames = []
        try:
            frames = await conn.frames()
        except Exception:  # noqa: BLE001 - what the client sees is not the subject here
            pass
        await asyncio.wait({conn.task})
        assert conn.status == 200  # no 4xx/5xx is possible any more: the status line was sent
        assert "run_completed" not in [f["event"] for f in frames]
        error = conn.task.exception()
        assert isinstance(error, BaseExceptionGroup)
        assert error.exceptions and all(type(e).__name__ == "ValidationError" for e in error.exceptions)

    asyncio.run(main())
