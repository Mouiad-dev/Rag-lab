import asyncio
import json
from datetime import UTC, datetime

import pytest
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.experiment_testing import InMemoryExperimentRunRepository
from rag_foundry_evaluation import EvaluationError, summarize_results

from tests.evaluation.test_runner import execute


@pytest.fixture(scope="module")
def output():
    return asyncio.run(execute())[0]


def test_summary_matches_config_and_keeps_bytes(output):
    new = summarize_results(output.results_json, recorded_by="tester")
    config = output.config
    assert new.results_json == output.results_json
    assert new.run_id == output.run_id
    assert new.dataset_id == config.dataset_id
    assert new.dataset_version == config.dataset_version
    assert new.code_version == config.code_version
    assert new.splits == config.splits
    assert [(t.label, t.technique_id) for t in new.techniques] == [(t.label, t.technique_id) for t in config.techniques]
    assert new.recorded_by == "tester"


def test_edited_metric_parses_but_hash_differs(output):
    payload = json.loads(output.results_json)
    payload["cases"][0]["metrics"] = {"edited": 1}
    edited = json.dumps(payload, sort_keys=True, indent=2) + "\n"
    first = summarize_results(output.results_json, recorded_by="t")
    second = summarize_results(edited, recorded_by="t")
    assert first.run_id == second.run_id
    assert first.results_sha256 != second.results_sha256
    repo = InMemoryExperimentRunRepository()
    now = datetime.now(UTC)
    one = asyncio.run(repo.record(LOCAL_DEV_SCOPE, first, now))
    two = asyncio.run(repo.record(LOCAL_DEV_SCOPE, second, now))
    rows = asyncio.run(repo.list_runs(LOCAL_DEV_SCOPE))
    assert len(rows) == 2
    assert one.id != two.id
    assert {row.id for row in rows} == {one.id, two.id}


@pytest.mark.parametrize("key,value", [("format", "other"), ("format_version", "2")])
def test_wrong_format_or_version(output, key, value):
    payload = json.loads(output.results_json)
    payload[key] = value
    with pytest.raises(EvaluationError) as info:
        summarize_results(json.dumps(payload), recorded_by="t")
    assert info.value.code == "results_format_unsupported"


@pytest.mark.parametrize(
    "text", ["not json", "[]", '{"format": "rag-foundry.eval-run-results", "format_version": "1"}']
)
def test_garbage_is_unsupported(text):
    with pytest.raises(EvaluationError) as info:
        summarize_results(text, recorded_by="t")
    assert info.value.code == "results_format_unsupported"


def test_config_edit_gives_run_id_mismatch(output):
    payload = json.loads(output.results_json)
    payload["config"]["code_version"] = "tampered"
    with pytest.raises(EvaluationError) as info:
        summarize_results(json.dumps(payload), recorded_by="t")
    assert info.value.code == "results_run_id_mismatch"
