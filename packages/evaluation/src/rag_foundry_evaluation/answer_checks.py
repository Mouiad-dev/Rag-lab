"""Answer checks of one test run: was the answer backed, were its sources right, did it decline when it should.

The caller asks the question through the real answer path and hands over an `AskedCase`. Two of the three checks
are plain comparisons with the judgments of the test set. Only the support check uses a model, and its verdict is
evaluator output, never truth. The result holds codes and counts only: no question, answer or document text.
"""

from __future__ import annotations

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

AnswerStatus = Literal["answered", "abstained", "ungrounded", "error", "not_run"]
Support = Literal["supported", "partially_supported", "unsupported", "not_judged"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CitedSpan(_Frozen):
    """One place an answer points to; `doc_key` is None when the test set does not know the file."""

    doc_key: str | None
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class AskedCase(_Frozen):
    """What the answer path returned. Texts stay in memory and are never written to the results."""

    status: Literal["answered", "abstained", "ungrounded"]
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

    answer_model: str
    judge_model: str
    n_questions: int
    n_not_run: int
    n_errors: int
    n_answered: int
    n_judged: int
    n_citations: int
    n_unanswerable: int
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


async def _support(judge: LlmJudge, chat: Any, case: EvalCase, asked: AskedCase) -> Support:
    try:
        item = JudgeItem(
            item_id=case.case_id,
            question=case.question,
            answer=asked.answer or "",
            evidence=tuple(JudgeEvidence(marker=marker, text=text) for marker, text in asked.evidence),
        )
    except ValidationError:
        return "not_judged"  # too long or empty for the rubric: no score instead of a cut text
    verdict = await judge.judge(item, chat=chat)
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
    clock: Callable[[], float] = time.monotonic,
) -> AnswerChecks:
    """Ask and check every question of `splits`.

    An outage (`is_outage`) is raised, so the job can try again. Any other failure is recorded for its question.
    Questions that would start after `time_limit_s` are recorded as `not_run`, never scored.
    """
    wanted, rows, begin = frozenset(splits), [], clock()
    for case in dataset.cases:
        if case.split not in wanted:
            continue
        common = {"case_id": case.case_id, "split": case.split, "answerable": case.answerable}
        started = clock()
        if started - begin >= time_limit_s:
            rows.append(AnswerRow(**common, status="not_run"))
            continue
        try:
            asked = await ask(case.question)
        except Exception as exc:
            if is_outage(exc):
                raise
            rows.append(AnswerRow(**common, status="error", error=f"{type(exc).__name__}:{getattr(exc, 'code', '')}"))
            continue
        answer_ms = round((clock() - started) * 1000, 3)
        support: Support | None = None
        if asked.status == "answered":
            support = await _support(judge, judge_chat, case, asked)
        rows.append(
            AnswerRow(
                **common,
                status=asked.status,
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
    judged = [row for row in answered if row.support not in (None, "not_judged")]
    # Questions that failed or did not run say nothing about declining.
    unanswerable = [row for row in rows if not row.answerable and row.status not in ("error", "not_run")]
    # The test set knows no right place for a question that the files cannot answer.
    cited = [row for row in answered if row.answerable]
    citations = sum(row.citations for row in cited)
    times = [row.answer_ms for row in rows if row.answer_ms is not None]
    return AnswerSummary(
        answer_model=checks.answer_model,
        judge_model=checks.judge_model,
        n_questions=len(rows),
        n_not_run=sum(row.status == "not_run" for row in rows),
        n_errors=sum(row.status == "error" for row in rows),
        n_answered=len(answered),
        n_judged=len(judged),
        n_citations=citations,
        n_unanswerable=len(unanswerable),
        # Partly supported answers do not count as backed by the source.
        faithfulness=_share(sum(row.support == "supported" for row in judged), len(judged)),
        citation_accuracy=_share(sum(row.citations_right for row in cited), citations),
        abstention_correctness=_share(sum(row.status == "abstained" for row in unanswerable), len(unanswerable)),
        median_answer_ms=round(statistics.median(times), 3) if times else None,
    )
