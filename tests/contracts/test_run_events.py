"""Run event v1 contract tests."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from rag_foundry_contracts import TERMINAL_EVENT_TYPES, RunEvent, RunEventType, decimal_string
from rag_foundry_contracts.export import render, schemas

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "packages" / "contracts" / "schemas"
RUNS = ROOT / "packages" / "contracts" / "fixtures" / "runs"
AT = "2026-12-04T10:00:00Z"


def _response() -> dict:
    return json.loads((RUNS / "response-answered.json").read_bytes().decode("utf-8"))


def _event(type_: str, data: dict, **over) -> dict:
    return {"run_id": "run-1", "seq": 1, "type": type_, "at": AT, "data": data, **over}


def _cases() -> dict[str, dict]:
    resp = _response()
    return {
        "run_started": {},
        "stage": {"name": "retrieving"},
        "evidence": {"evidence": resp["evidence"][0]},
        "answer_delta": {"text": "partial"},
        "approval_required": {
            "approval_id": "a1",
            "source_id": "s1",
            "tool": "write_note",
            "status": "pending",
        },
        "run_completed": {"response": {**resp, "run_id": "run-1"}},
        "run_failed": {"code": "run_interrupted", "retryable": True},
        "run_cancelled": {},
    }


@pytest.mark.parametrize("type_", [t.value for t in RunEventType])
def test_every_type_round_trips(type_):
    event = RunEvent.model_validate(_event(type_, _cases()[type_]))
    assert event.type.value == type_
    assert RunEvent.model_validate_json(event.model_dump_json()) == event


@pytest.mark.parametrize("phase", ["started", "finished", "failed"])
def test_v1_2_stage_phases_round_trip(phase):
    data = {"name": "retrieving", "phase": phase}
    if phase != "started":
        data["elapsed_ms"] = 12
        data["cost_usd"] = "0"
    event = RunEvent.model_validate(_event("stage", data))
    assert event.contract_version == "1.2"
    assert RunEvent.model_validate_json(event.model_dump_json()) == event


def test_legacy_stage_validates_without_phase():
    event = RunEvent.model_validate(_event("stage", {"name": "retrieving"}))
    assert event.data.phase is None


@pytest.mark.parametrize(
    "data",
    [
        {"name": "retrieving", "phase": "started", "elapsed_ms": 0},
        {"name": "retrieving", "elapsed_ms": 0},
        {"name": "picking"},
    ],
)
def test_rejects_metrics_on_started_or_legacy_and_nonlegacy_v1_1_stage(data):
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("stage", data))


@pytest.mark.parametrize("cost", ["-1", "1e-5", "abc", " 1"])
def test_rejects_bad_stage_cost(cost):
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("stage", {"name": "retrieving", "phase": "finished", "cost_usd": cost}))


def test_decimal_string_formats_and_rejects_values():
    assert decimal_string(Decimal("0")) == "0"
    assert Decimal(decimal_string(Decimal("0.0000000000000000001"))) == Decimal("0.0000000000000000001")
    with pytest.raises(ValueError):
        decimal_string(Decimal("-1"))


def test_run_event_version_defaults_to_1_2():
    assert RunEvent.model_validate(_event("run_started", {})).contract_version == "1.2"


def test_all_types_covered_and_terminal_set():
    assert set(_cases()) == {t.value for t in RunEventType}
    assert {t.value for t in TERMINAL_EVENT_TYPES} == {"run_completed", "run_failed", "run_cancelled"}
    assert RunEvent.model_validate(_event("run_failed", _cases()["run_failed"])).is_terminal
    assert not RunEvent.model_validate(_event("stage", _cases()["stage"])).is_terminal


@pytest.mark.parametrize(
    ("type_", "other"),
    [("stage", "answer_delta"), ("run_started", "stage"), ("run_failed", "run_cancelled")],
)
def test_rejects_type_data_mismatch(type_, other):
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event(type_, _cases()[other]))


def test_rejects_naive_and_non_utc_at():
    for at in ("2026-12-04T10:00:00", "2026-12-04T10:00:00+02:00"):
        with pytest.raises(ValidationError):
            RunEvent.model_validate(_event("run_started", {}, at=at))


@pytest.mark.parametrize("seq", [0, -1])
def test_rejects_bad_seq(seq):
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("run_started", {}, seq=seq))


def test_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("run_started", {}, extra=1))
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("stage", {"name": "retrieving", "extra": 1}))


@pytest.mark.parametrize("version", ["2.0", "x", ""])
def test_rejects_wrong_version(version):
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("run_started", {}, contract_version=version))


def test_completed_with_other_run_id_rejected():
    data = {"response": {**_response(), "run_id": "other"}}
    with pytest.raises(ValidationError, match="same run_id"):
        RunEvent.model_validate(_event("run_completed", data))


def test_arabic_delta_round_trips():
    text = "\u0627\u0644\u0639\u0631\u0628\u064a\u0629"
    event = RunEvent.model_validate(_event("answer_delta", {"text": text}))
    assert RunEvent.model_validate_json(event.model_dump_json()).data.text == text


@pytest.mark.parametrize("text", ["", "x" * 4001])
def test_rejects_bad_delta_length(text):
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("answer_delta", {"text": text}))


@pytest.mark.parametrize("code", ["Bad", "", "a" * 65, "has-dash"])
def test_rejects_bad_failure_code(code):
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("run_failed", {"code": code, "retryable": False}))


def test_rejects_bad_approval_status():
    data = {**_cases()["approval_required"], "status": "approved"}
    with pytest.raises(ValidationError):
        RunEvent.model_validate(_event("approval_required", data))


def test_committed_schema_matches_models():
    name = "run-event.v1.json"
    committed = (SCHEMA_DIR / name).read_bytes().decode("utf-8")
    assert committed == render(schemas()[name]), f"{name} drifted; run the export module"


def test_json_schema_is_discriminated_per_type():
    schema = schemas()["run-event.v1.json"]
    assert "oneOf" in schema
    assert schema["discriminator"]["propertyName"] == "type"
    mapping = schema["discriminator"]["mapping"]
    assert set(mapping) == {t.value for t in RunEventType}
    defs = schema["$defs"]
    for type_, ref in mapping.items():
        branch = defs[ref.rsplit("/", 1)[1]]
        assert branch["properties"]["type"]["const"] == type_
        assert {"type", "data"} <= set(branch["required"])
    completed = defs[mapping["run_completed"].rsplit("/", 1)[1]]
    assert completed["properties"]["data"]["$ref"].endswith("/CompletedData")
    started = defs[mapping["run_started"].rsplit("/", 1)[1]]
    assert started["properties"]["data"]["$ref"].endswith("/EmptyData")


def test_stream_fixture_validates_in_order():
    lines = (ROOT / "packages" / "contracts" / "fixtures" / "run_events" / "stream.jsonl").read_bytes().decode("utf-8")
    events = [RunEvent.model_validate_json(line) for line in lines.splitlines()]
    assert [e.seq for e in events] == sorted({e.seq for e in events})
    assert events[0].type is RunEventType.RUN_STARTED
    assert events[-1].is_terminal
    assert not any(e.is_terminal for e in events[:-1])


def test_v1_2_stream_fixture_validates_in_order():
    path = ROOT / "packages" / "contracts" / "fixtures" / "run_events" / "stream-v1.2.jsonl"
    lines = path.read_bytes().decode("utf-8")
    events = [RunEvent.model_validate_json(line) for line in lines.splitlines()]
    assert [e.seq for e in events] == sorted({e.seq for e in events})
    assert events[0].type is RunEventType.RUN_STARTED
    assert events[-1].is_terminal
    assert not any(e.is_terminal for e in events[:-1])
    stages = [e.data for e in events if e.type is RunEventType.STAGE]
    assert [(stage.name, stage.phase) for stage in stages] == [
        (name, phase)
        for name in ("understanding", "retrieving", "picking", "generating", "checking_citations")
        for phase in ("started", "finished")
    ]
