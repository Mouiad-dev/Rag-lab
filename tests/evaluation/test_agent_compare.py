import pytest
from rag_foundry_evaluation import AgentRun, EvaluationError, compare_single_vs_multi


class StepClock:
    """Each reading advances by the next step, so wall times are exact."""

    def __init__(self, steps):
        self._steps = list(steps)
        self._now = 100.0

    def __call__(self):
        self._now += self._steps.pop(0) if self._steps else 0.0
        return self._now


CASES = ["c1", "c2", "c3"]
SINGLE = {
    "c1": AgentRun("answered", 3, 30, 9),
    "c2": AgentRun("answered", 4, 40, 12),
    "c3": AgentRun("abstained", 2, 20, 4),
}
MULTI = {
    "c1": AgentRun("answered", 8, 90, 25, fan_out=2),
    "c2": AgentRun("abstained", 9, 100, 30, fan_out=2, disagreements=1),
    "c3": AgentRun("answered", 5, 50, 14, fan_out=1),
}


def test_three_scripted_cases_give_exact_rows_and_totals():
    # reading pairs per run: (start, end) -> elapsed seconds 0.010, 0.040 | 0.020, 0.050 | 0.030, 0.060
    clock = StepClock([0.0, 0.010, 0.0, 0.040, 0.0, 0.020, 0.0, 0.050, 0.0, 0.030, 0.0, 0.060])
    result = compare_single_vs_multi(CASES, lambda c: SINGLE[c], lambda c: MULTI[c], clock=clock)
    rows = [
        (r.case_id, r.mode, r.status, r.calls, r.input_tokens, r.output_tokens, r.fan_out, r.disagreements)
        for r in result.rows
    ]
    assert rows == [
        ("c1", "single", "answered", 3, 30, 9, 1, 0),
        ("c1", "multi", "answered", 8, 90, 25, 2, 0),
        ("c2", "single", "answered", 4, 40, 12, 1, 0),
        ("c2", "multi", "abstained", 9, 100, 30, 2, 1),
        ("c3", "single", "abstained", 2, 20, 4, 1, 0),
        ("c3", "multi", "answered", 5, 50, 14, 1, 0),
    ]
    assert [round(r.wall_ms) for r in result.rows] == [10, 40, 20, 50, 30, 60]
    single, multi = result.single, result.multi
    assert (single.cases, single.calls, single.input_tokens, single.output_tokens) == (3, 9, 90, 25)
    assert (single.answered, single.fan_out, single.disagreements, round(single.wall_ms)) == (2, 3, 0, 60)
    assert (multi.cases, multi.calls, multi.input_tokens, multi.output_tokens) == (3, 22, 240, 69)
    assert (multi.answered, multi.fan_out, multi.disagreements, round(multi.wall_ms)) == (2, 5, 1, 150)
    # fixture assertion: the multi-agent mode never uses fewer calls than one agent here
    assert all(m.calls >= s.calls for s, m in zip(result.rows[0::2], result.rows[1::2], strict=True))


def test_a_runner_must_return_an_agent_run():
    with pytest.raises(EvaluationError) as info:
        compare_single_vs_multi(["c1"], lambda c: {"status": "answered"}, lambda c: SINGLE[c], clock=lambda: 0.0)
    assert info.value.code == "invalid_agent_run"


def test_no_cases_gives_empty_totals():
    result = compare_single_vs_multi([], lambda c: SINGLE[c], lambda c: MULTI[c], clock=lambda: 0.0)
    assert result.rows == () and result.single.cases == 0 and result.multi.calls == 0


def test_module_does_not_import_answering():
    import rag_foundry_evaluation.agent_compare as module

    source = open(module.__file__, encoding="utf-8").read()
    assert "rag_foundry_answering" not in source
