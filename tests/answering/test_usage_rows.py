from decimal import Decimal

from rag_foundry_answering.cost_estimate import RunEstimate, StepEstimate
from rag_foundry_answering.stages import StageUsage
from rag_foundry_answering.usage_rows import build_run_usage
from rag_foundry_providers.usage import Operation, TokenSource, Usage


def u(profile, cost, *, provider="p", inp=10, out=5, cached=2):
    return Usage(
        profile_id=profile,
        provider=provider,
        model="m",
        operation=Operation.CHAT,
        input_tokens=inp,
        output_tokens=out,
        cache_read_input_tokens=cached,
        token_source=TokenSource.PROVIDER,
        latency_ms=1.0,
        estimated_cost_usd=cost,
    )


def build(summaries, unclaimed=(), estimate=None, local=None, question="q"):
    return build_run_usage(
        run_id="r1",
        actor="a",
        technique_id="R01",
        question=question,
        status="answered",
        summaries=summaries,
        unclaimed=unclaimed,
        estimate=estimate,
        local_by_profile=local or {},
    )


def stage(name, *records):
    return StageUsage(name, "finished", tuple(records))


def test_all_local():
    out = build([stage("generating", u("l", Decimal(0)))], local={"l": True})
    row = out.steps[0]
    assert row.cost_usd == Decimal(0) and row.local is True
    assert out.cost_usd == Decimal(0)
    assert (row.input_tokens, row.output_tokens, row.cached_tokens) == (10, 5, 2)
    assert row.provider == "p" and row.model_profile_id == "l"


def test_paid_known_cost_header_exact():
    out = build(
        [stage("understanding", u("e", Decimal("0.0001"))), stage("generating", u("c", Decimal("0.0023")))],
        local={"e": True, "c": False},
    )
    assert out.cost_usd == Decimal("0.0024")
    assert [s.local for s in out.steps] == [True, False]


def test_unknown_cost_makes_row_and_header_none():
    out = build([stage("generating", u("c", None)), stage("retrieving")], local={"c": False})
    assert out.steps[0].cost_usd is None and out.cost_usd is None
    assert out.steps[1].cost_usd == Decimal(0)


def test_two_profiles_in_one_stage():
    out = build(
        [stage("generating", u("a", Decimal(0), provider="x"), u("b", Decimal("1"), provider="y"))],
        local={"a": True, "b": False},
    )
    row = out.steps[0]
    assert row.model_profile_id is None and row.provider is None and row.local is False


def test_missing_profile_in_map_is_not_local():
    out = build([stage("generating", u("a", Decimal(0)))])
    assert out.steps[0].local is False


def test_stage_without_records():
    row = build([stage("picking")]).steps[0]
    assert row.local is None and row.input_tokens == 0 and row.cached_tokens == 0
    assert row.cost_usd == Decimal(0) and row.model_profile_id is None


def test_repeated_names_merged_in_first_seen_order():
    out = build(
        [
            stage("retrieving", u("a", Decimal(1))),
            stage("generating", u("a", Decimal(1))),
            stage("retrieving", u("a", Decimal(1))),
        ],
        local={"a": True},
    )
    assert [s.step for s in out.steps] == ["retrieving", "generating"]
    assert out.steps[0].input_tokens == 20 and out.steps[0].cost_usd == Decimal(2)


def test_unclaimed_becomes_other_and_estimate_applies():
    est = RunEstimate((StepEstimate("generating", "c", "p", False, 1, 1, Decimal("0.5")),), Decimal("0.5"), 1)
    out = build([stage("generating", u("c", Decimal("0.1")))], unclaimed=[u("z", Decimal(0))], estimate=est)
    assert [s.step for s in out.steps] == ["generating", "other"]
    assert out.steps[0].estimated_max_usd == Decimal("0.5")
    assert out.steps[1].estimated_max_usd is None
    assert out.estimated_max_usd == Decimal("0.5")
    assert build([stage("generating")]).estimated_max_usd is None
    assert all(s.step != "other" for s in build([stage("generating")], unclaimed=()).steps)


def test_arabic_preview_is_160_code_points():
    question = "\u0645\u0627 \u0647\u064a" * 60
    assert len(question) == 300 and all("\u0600" <= c <= "\u06ff" or c == " " for c in question)
    out = build([], question=question)
    assert len(out.question_preview) == 160 and out.question_preview == question[:160]
