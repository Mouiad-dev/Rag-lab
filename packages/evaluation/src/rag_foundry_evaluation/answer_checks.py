"""Answer checks of one test run: was the answer backed, were its sources right, did it decline when it should.

The caller asks the question through the real answer path and hands over an `AskedCase`. Two of the three checks
are plain comparisons with the judgments of the test set. Only the support check uses a model, and its verdict is
evaluator output, never truth. The result holds codes and counts only: no question, answer or document text.
"""

from __future__ import annotations

import asyncio
import statistics
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .dataset import EvalCase, EvalDataset
from .judge import JudgeEvidence, JudgeItem, LlmJudge

ANSWER_CHECKS_FORMAT_VERSION = "1"
# A cited place counts as right when it shares at least this part of the shorter of the two texts.
CITATION_MIN_OVERLAP = 0.5

# "abstained" is a real "I don't know". "withheld" means the app hid a reply it could not use (cut off, no source).
AnswerStatus = Literal["answered", "abstained", "withheld", "ungrounded", "error", "not_run"]
# "not_judged": the checking model failed or gave no usable verdict. "too_long": it was never asked.
Support = Literal["supported", "partially_supported", "unsupported", "not_judged", "too_long"]
_VERDICTS = ("supported", "partially_supported", "unsupported")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CitedSpan(_Frozen):
    """One place an answer points to; `doc_key` is None when the test set does not know the file."""

    doc_key: str | None
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class AskedCase(_Frozen):
    """What the answer path returned. Texts stay in memory and are never written to the results."""

    status: Literal["answered", "abstained", "withheld", "ungrounded"]
    reason: str | None = None  # the code behind "abstained" or "withheld"
    answer: str | None = None
    # One entry per citation marker; a marker may cover several places.
    citations: tuple[tuple[CitedSpan, ...], ...] = ()
    evidence: tuple[tuple[str, str], ...] = ()


class AnswerRow(_Frozen):
    case_id: str
    split: str
    answerable: bool
    status: AnswerStatus
    error: str | None = None
    reason: str | None = None
    citations: int = 0
    citations_right: int = 0
    support: Support | None = None
    answer_ms: float | None = None


class AnswerChecks(_Frozen):
    format_version: Literal["1"] = ANSWER_CHECKS_FORMAT_VERSION
    technique_id: str
    answer_model: str
    judge_model: str
    rubric_id: str
    rubric_version: str
    prompt_sha256: str
    citation_min_overlap: float
    rows: tuple[AnswerRow, ...]


class AnswerSummary(_Frozen):
    """Scores of one split. A score is None when no question could be used for it."""

    technique_id: str
    answer_model: str
    judge_model: str
    n_questions: int
    n_not_run: int
    n_errors: int
    n_answered: int
    n_withheld: int
    n_judged: int
    n_too_long: int
    n_citations: int
    n_unanswerable: int
    n_unanswerable_total: int  # with the ones that failed or did not run
    faithfulness: float | None
    citation_accuracy: float | None
    abstention_correctness: float | None
    median_answer_ms: float | None


def citation_is_right(case: EvalCase, places: Iterable[CitedSpan]) -> bool:
    for place in places:
        for span in case.relevant:
            if place.doc_key != span.doc_key:
                continue
            shared = min(place.end, span.end) - max(place.start, span.start)
            shorter = min(place.end - place.start, span.end - span.start)
            if shorter > 0 and shared / shorter >= CITATION_MIN_OVERLAP:
                return True
    return False


def _error_code(exc: Exception) -> str:
    """Type and reason code only; an error message may hold text of a question."""
    return f"{type(exc).__name__}:{getattr(exc, 'code', None) or getattr(exc, 'reason', None) or ''}"


async def _support(
    judge: LlmJudge,
    chat: Any,
    case: EvalCase,
    asked: AskedCase,
    *,
    is_outage: Callable[[Exception], bool],
    seconds_left: float,
) -> Support:
    try:
        item = JudgeItem(
            item_id=case.case_id,
            question=case.question,
            answer=asked.answer or "",
            evidence=tuple(JudgeEvidence(marker=marker, text=text) for marker, text in asked.evidence),
        )
    except ValidationError:
        return "too_long"  # over the limits of the rubric: no score instead of a cut text
    try:
        verdict = await asyncio.wait_for(judge.judge(item, chat=chat), seconds_left)
    except Exception as exc:
        if is_outage(exc):
            raise
        return "not_judged"  # the answer itself is still good
    return verdict.label if verdict.status == "ok" else "not_judged"  # type: ignore[return-value]


async def check_answers(
    dataset: EvalDataset,
    *,
    splits: Iterable[str],
    technique_id: str,
    answer_model: str,
    ask: Callable[[str], Awaitable[AskedCase]],
    judge: LlmJudge,
    judge_chat: Any,
    is_outage: Callable[[Exception], bool],
    time_limit_s: float,
    hard_limit_s: float,
    started_at: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> AnswerChecks:
    """Ask and check every question of `splits`.

    An outage (`is_outage`) is raised, so the job can try again. Any other failure is recorded for its question.
    Questions that would start after `time_limit_s` are recorded as `not_run`, never scored. A call still open at
    `hard_limit_s` is stopped, so the results can be saved before the job's own limit. Both count from `started_at`
    (a `clock` value), or from now.
    """
    wanted, rows = frozenset(splits), []
    begin = clock() if started_at is None else started_at
    for case in dataset.cases:
        if case.split not in wanted:
            continue
        common = {"case_id": case.case_id, "split": case.split, "answerable": case.answerable}
        started = clock()
        if started - begin >= time_limit_s:
            rows.append(AnswerRow(**common, status="not_run"))
            continue
        try:
            asked = await asyncio.wait_for(ask(case.question), hard_limit_s - (started - begin))
        except Exception as exc:
            if is_outage(exc):
                raise
            rows.append(AnswerRow(**common, status="error", error=_error_code(exc)))
            continue
        answered_at = clock()
        answer_ms = round((answered_at - started) * 1000, 3)
        support: Support | None = None
        if asked.status == "answered":
            support = await _support(
                judge,
                judge_chat,
                case,
                asked,
                is_outage=is_outage,
                seconds_left=max(hard_limit_s - (answered_at - begin), 0.0),
            )
        rows.append(
            AnswerRow(
                **common,
                status=asked.status,
                reason=asked.reason,
                citations=len(asked.citations),
                citations_right=sum(citation_is_right(case, places) for places in asked.citations),
                support=support,
                answer_ms=answer_ms,
            )
        )
    return AnswerChecks(
        technique_id=technique_id,
        answer_model=answer_model,
        judge_model=judge_chat.profile.model,
        rubric_id=judge.rubric.rubric_id,
        rubric_version=judge.rubric.rubric_version,
        prompt_sha256=judge.rubric.prompt_sha256(),
        citation_min_overlap=CITATION_MIN_OVERLAP,
        rows=tuple(rows),
    )


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 6) if whole else None


def read_answer_checks(results: Mapping[str, Any]) -> AnswerChecks | None:
    """The answer checks of a stored results document; None for a search-only record."""
    raw = results.get("answers")
    return None if raw is None else AnswerChecks.model_validate(raw)


def summarize_answers(checks: AnswerChecks, split: str) -> AnswerSummary | None:
    rows = [row for row in checks.rows if row.split == split]
    if not rows:
        return None
    answered = [row for row in rows if row.status == "answered"]
    judged = [row for row in answered if row.support in _VERDICTS]
    unanswerable_all = [row for row in rows if not row.answerable]
    # Questions that failed or did not run say nothing about declining. A withheld reply stays in: the app tried to
    # answer, so it is not a right "I don't know".
    unanswerable = [row for row in unanswerable_all if row.status not in ("error", "not_run")]
    # The test set knows no right place for a question that the files cannot answer.
    cited = [row for row in answered if row.answerable]
    citations = sum(row.citations for row in cited)
    # A decline can end before any chat call, so it says nothing about the time of an answer.
    times = [row.answer_ms for row in answered if row.answer_ms is not None]
    return AnswerSummary(
        technique_id=checks.technique_id,
        answer_model=checks.answer_model,
        judge_model=checks.judge_model,
        n_questions=len(rows),
        n_not_run=sum(row.status == "not_run" for row in rows),
        n_errors=sum(row.status == "error" for row in rows),
        n_answered=len(answered),
        n_withheld=sum(row.status == "withheld" for row in rows),
        n_judged=len(judged),
        n_too_long=sum(row.support == "too_long" for row in answered),
        n_citations=citations,
        n_unanswerable=len(unanswerable),
        n_unanswerable_total=len(unanswerable_all),
        # Partly supported answers do not count as backed by the source.
        faithfulness=_share(sum(row.support == "supported" for row in judged), len(judged)),
        citation_accuracy=_share(sum(row.citations_right for row in cited), citations),
        abstention_correctness=_share(sum(row.status == "abstained" for row in unanswerable), len(unanswerable)),
        median_answer_ms=round(statistics.median(times), 3) if times else None,
    )
