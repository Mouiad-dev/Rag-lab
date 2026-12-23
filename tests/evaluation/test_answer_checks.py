import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from rag_foundry_evaluation import (
    AskedCase,
    CitedSpan,
    EvalCase,
    EvalDataset,
    EvalDocument,
    RelevantSpan,
    check_answers,
    read_answer_checks,
    summarize_answers,
)
from rag_foundry_evaluation.answer_checks import citation_is_right
from rag_foundry_evaluation.judge import RUBRIC_ANSWER_SUPPORT_V1

PRIVATE_TEXT = "zebra-private-words"


def _case(case_id, *, answerable=True, split="validation"):
    spans = (RelevantSpan(doc_key="doc", start=100, end=140, grade=1, quote="q" * 40),) if answerable else ()
    return EvalCase(
        case_id=case_id,
        question=f"{PRIVATE_TEXT} {case_id}?",
        language="en",
        split=split,
        answerable=answerable,
        relevant=spans,
    )


def _dataset(*cases):
    return EvalDataset(
        format="rag-foundry.eval-dataset",
        format_version="1",
        dataset_id="set",
        dataset_version="1",
        description="",
        documents=(EvalDocument(doc_key="doc", text_sha256="0" * 64, length=1000),),
        cases=cases,
    )


def _answer(start=100, end=140, doc="doc", text="yes"):
    return AskedCase(
        status="answered",
        answer=text,
        citations=((CitedSpan(doc_key=doc, start=start, end=end),),),
        evidence=(("S1", PRIVATE_TEXT),),
    )


class _Judge:
    rubric = RUBRIC_ANSWER_SUPPORT_V1

    def __init__(self, labels):
        self.labels, self.seen = labels, []

    async def judge(self, item, *, chat):
        self.seen.append(item.item_id)
        label = self.labels.get(item.item_id, "supported")
        if isinstance(label, Exception):
            raise label
        if label == "hangs":
            await asyncio.sleep(60)
        return SimpleNamespace(status="invalid_output" if label is None else "ok", label=label)


def _check(dataset, replies, labels=None, **over):
    judge = _Judge(labels or {})

    async def ask(question):
        reply = replies[question.split()[-1].rstrip("?")]
        if isinstance(reply, Exception):
            raise reply
        if reply == "hangs":
            await asyncio.sleep(60)
        return reply

    args = {
        "splits": ("dev", "validation"),
        "technique_id": "R02",
        "answer_model": "m",
        "ask": ask,
        "judge": judge,
        "judge_chat": SimpleNamespace(profile=SimpleNamespace(model="j")),
        "is_outage": lambda exc: isinstance(exc, ConnectionError),
        "time_limit_s": 60.0,
        "hard_limit_s": 90.0,
        **over,
    }
    return asyncio.run(check_answers(dataset, **args)), judge


def test_scores_use_only_the_questions_that_can_carry_them():
    dataset = _dataset(
        _case("good"),
        _case("half"),
        _case("wrong-place"),
        _case("gave-up"),
        _case("knows-not", answerable=False),
        _case("made-up", answerable=False),
        _case("broken"),
    )
    replies = {
        "good": _answer(),
        "half": _answer(),
        "wrong-place": _answer(start=500, end=540),
        "gave-up": AskedCase(status="abstained"),
        "knows-not": AskedCase(status="abstained"),
        "made-up": _answer(start=500, end=540),
        "broken": ValueError(PRIVATE_TEXT),
    }
    checks, judge = _check(dataset, replies, {"half": "partially_supported", "made-up": "unsupported"})
    summary = summarize_answers(checks, "validation")
    assert judge.seen == ["good", "half", "wrong-place", "made-up"]  # nothing to judge without an answer
    assert summary.faithfulness == 0.5  # a partly backed answer is not backed
    assert summary.citation_accuracy == pytest.approx(2 / 3, abs=1e-6)  # "made-up" has no known right place
    assert summary.abstention_correctness == 0.5
    assert (summary.n_questions, summary.n_answered, summary.n_judged) == (7, 4, 4)
    assert (summary.n_errors, summary.n_unanswerable, summary.n_citations) == (1, 2, 3)
    assert summary.median_answer_ms is not None


def test_missing_scores_are_none_and_never_zero():
    checks, _ = _check(_dataset(_case("a")), {"a": _answer()}, {"a": None})
    summary = summarize_answers(checks, "validation")
    assert summary.faithfulness is None and summary.n_judged == 0  # the judge gave no usable verdict
    assert summary.abstention_correctness is None  # no question without an answer in this set
    assert summarize_answers(checks, "dev") is None

    checks, _ = _check(_dataset(_case("a", answerable=False)), {"a": AskedCase(status="abstained")})
    summary = summarize_answers(checks, "validation")
    assert summary.faithfulness is None and summary.citation_accuracy is None
    assert summary.abstention_correctness == 1.0


def test_too_long_evidence_is_not_judged_instead_of_cut():
    reply = AskedCase(status="answered", answer="yes", evidence=(("S1", "x" * 4001),))
    checks, judge = _check(_dataset(_case("a")), {"a": reply})
    assert checks.rows[0].support == "too_long" and judge.seen == []
    assert summarize_answers(checks, "validation").n_too_long == 1


def test_an_outage_stops_the_test_and_other_errors_do_not():
    with pytest.raises(ConnectionError):
        _check(_dataset(_case("a"), _case("b")), {"a": ConnectionError(), "b": _answer()})
    checks, _ = _check(_dataset(_case("a"), _case("b")), {"a": ValueError(PRIVATE_TEXT), "b": _answer()})
    assert [(row.status, row.error) for row in checks.rows] == [("error", "ValueError:"), ("answered", None)]


def test_questions_after_the_time_limit_are_marked_not_run():
    ticks = iter([0.0, 0.0, 9.0, 11.0])
    checks, _ = _check(
        _dataset(_case("a"), _case("b", answerable=False)),
        {"a": _answer()},
        time_limit_s=10.0,
        clock=lambda: next(ticks),
    )
    assert [row.status for row in checks.rows] == ["answered", "not_run"]
    summary = summarize_answers(checks, "validation")
    assert summary.n_not_run == 1 and summary.n_unanswerable == 0 and summary.abstention_correctness is None


def test_the_time_limit_counts_from_the_start_of_the_job():
    checks, judge = _check(
        _dataset(_case("a")), {"a": _answer()}, time_limit_s=10.0, started_at=0.0, clock=lambda: 11.0
    )
    assert [row.status for row in checks.rows] == ["not_run"] and judge.seen == []


def test_a_call_still_open_at_the_hard_limit_is_stopped_and_the_rest_is_kept():
    checks, _ = _check(_dataset(_case("a"), _case("b")), {"a": "hangs", "b": _answer()}, hard_limit_s=0.05)
    assert (checks.rows[0].status, checks.rows[0].error) == ("error", "TimeoutError:")
    checks, _ = _check(_dataset(_case("a")), {"a": _answer()}, {"a": "hangs"}, hard_limit_s=0.05)
    assert (checks.rows[0].status, checks.rows[0].support) == ("answered", "not_judged")


def test_a_failed_check_keeps_the_answer_and_an_outage_of_the_checking_model_stops_the_test():
    checks, _ = _check(
        _dataset(_case("a"), _case("b")), {"a": _answer(), "b": _answer()}, {"a": ValueError(PRIVATE_TEXT)}
    )
    assert [(row.status, row.support) for row in checks.rows] == [("answered", "not_judged"), ("answered", "supported")]
    assert PRIVATE_TEXT not in checks.model_dump_json()
    with pytest.raises(ConnectionError):
        _check(_dataset(_case("a")), {"a": _answer()}, {"a": ConnectionError()})


def test_a_withheld_reply_is_not_a_right_decline():
    checks, judge = _check(
        _dataset(_case("cut", answerable=False), _case("knows-not", answerable=False), _case("late", answerable=False)),
        {
            "cut": AskedCase(status="withheld", reason="truncated_output"),
            "knows-not": AskedCase(status="abstained", reason="model_declined"),
            "late": ValueError(),
        },
    )
    summary = summarize_answers(checks, "validation")
    assert summary.abstention_correctness == 0.5
    assert (summary.n_withheld, summary.n_unanswerable, summary.n_unanswerable_total) == (1, 2, 3)
    assert checks.rows[0].reason == "truncated_output" and judge.seen == []


def test_time_per_answer_leaves_out_declined_questions():
    ticks = iter([0.0, 0.0, 0.1, 1.0, 5.0])
    checks, _ = _check(
        _dataset(_case("a"), _case("b")),
        {"a": AskedCase(status="abstained", reason="low_score"), "b": _answer()},
        clock=lambda: next(ticks),
    )
    assert summarize_answers(checks, "validation").median_answer_ms == 4000.0


def test_held_out_questions_are_never_asked():
    checks, judge = _check(_dataset(_case("a"), _case("h", split="held_out")), {"a": _answer()})
    assert [row.case_id for row in checks.rows] == ["a"] and judge.seen == ["a"]


def test_results_hold_no_question_answer_or_file_text():
    checks, _ = _check(
        _dataset(_case("a"), _case("b")), {"a": _answer(text=PRIVATE_TEXT), "b": ValueError(PRIVATE_TEXT)}
    )
    assert PRIVATE_TEXT not in checks.model_dump_json()


@pytest.mark.parametrize(
    ("start", "end", "doc", "right"),
    [
        (100, 140, "doc", True),
        (0, 900, "doc", True),  # the piece holds the whole right text
        (110, 120, "doc", True),  # the cited block is inside the right text
        (130, 170, "doc", False),  # only an edge is shared
        (140, 180, "doc", False),
        (100, 140, "other", False),
        (100, 140, None, False),
    ],
)
def test_citation_is_right_by_shared_text(start, end, doc, right):
    assert citation_is_right(_case("a"), [CitedSpan(doc_key=doc, start=start, end=end)]) is right


def test_stored_checks_round_trip_and_old_records_have_none():
    checks, _ = _check(_dataset(_case("a")), {"a": _answer()})
    assert read_answer_checks({"answers": json.loads(checks.model_dump_json())}) == checks
    assert read_answer_checks({}) is None
    with pytest.raises(ValidationError):
        read_answer_checks({"answers": {"rows": "x"}})
