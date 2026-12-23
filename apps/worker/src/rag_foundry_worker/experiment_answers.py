"""Ask the questions of a test set through the real answer path and reduce each reply to what the checks need."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from rag_foundry_answering.runner import LocalRunner
from rag_foundry_contracts.runs import AbstentionReason, RunRequest, RunResponse, RunStatus
from rag_foundry_contracts.source import SourceAnchor
from rag_foundry_domain import Scope
from rag_foundry_evaluation import AskedCase, CitedSpan, LlmJudge
from rag_foundry_indexing.context_expansion import ViewSource
from rag_foundry_providers.errors import (
    BudgetError,
    ProviderCallError,
    ProviderError,
    UnsupportedRequestError,
)

# Ask always searches by meaning (R02) today, whatever search type the test measures.
ANSWER_TECHNIQUE_ID = "R02"
# Both count from the start of the job, which may take 30 minutes. No new question starts after the first limit, and
# a call that is still open at the second one is stopped, so the results are always saved.
ANSWER_TIME_LIMIT_S = 1200.0
ANSWER_HARD_LIMIT_S = 1680.0

# The app or the model said that the files do not have the answer. Every other reason hides an unusable reply.
_DECLINED = frozenset({AbstentionReason.NO_EVIDENCE, AbstentionReason.LOW_SCORE, AbstentionReason.MODEL_DECLINED})
# These say something about one question, not about the model server.
_QUESTION_REASONS = frozenset(
    {"timeout", "bad_response", "input_too_long", "invalid_request", "invalid_structured_output", "refused"}
)


def is_outage(exc: Exception) -> bool:
    """True when the next question would fail too, so the job should stop and be tried again."""
    if isinstance(exc, ProviderCallError):
        return exc.reason not in _QUESTION_REASONS
    return isinstance(exc, ProviderError) and not isinstance(exc, BudgetError | UnsupportedRequestError)


@dataclass(frozen=True)
class AnswerRuntime:
    runner: LocalRunner
    judge_chat: Any
    judge: LlmJudge = field(default_factory=LlmJudge)
    time_limit_s: float = ANSWER_TIME_LIMIT_S
    hard_limit_s: float = ANSWER_HARD_LIMIT_S


def _span(anchor: SourceAnchor, sources: Mapping[str, ViewSource]) -> tuple[str, int, int] | None:
    """(view id, start, end) in the whole text. Anchor ranges count inside their block."""
    source = sources.get(anchor.source.extraction_view_id)
    block = next((b for b in source.blocks if b.block_id == anchor.block_id), None) if source is not None else None
    if source is None or block is None:
        return None
    if anchor.text_range is None:
        return source.extraction_view_id, block.start, block.end
    return source.extraction_view_id, block.start + anchor.text_range.start, block.start + anchor.text_range.end


def reduce_response(
    response: RunResponse, *, sources: Mapping[str, ViewSource], view_to_doc: Mapping[str, str]
) -> AskedCase:
    citations = tuple(
        tuple(
            CitedSpan(doc_key=view_to_doc.get(span[0]), start=span[1], end=span[2])
            for anchor in citation.anchors
            if (span := _span(anchor, sources)) is not None
        )
        for citation in response.citations
    )
    evidence = []
    for item in response.evidence:
        if not item.used:
            continue  # the model never saw it
        spans = [span for anchor in item.anchors if (span := _span(anchor, sources)) is not None]
        evidence.append((item.marker, "\n".join(sources[view].text[start:end] for view, start, end in spans)))
    reason = response.abstention_reason
    withheld = response.status is RunStatus.ABSTAINED and reason not in _DECLINED
    return AskedCase(
        status="withheld" if withheld else response.status.value,
        reason=None if reason is None else reason.value,
        answer=response.answer,
        citations=citations,
        evidence=tuple(evidence),
    )


def make_ask(
    runtime: AnswerRuntime,
    *,
    scope: Scope,
    index_version_id: str,
    actor: str,
    sources: Mapping[str, ViewSource],
    view_to_doc: Mapping[str, str],
) -> Callable[[str], Awaitable[AskedCase]]:
    async def ask(question: str) -> AskedCase:
        request = RunRequest(question=question, technique_id=ANSWER_TECHNIQUE_ID, index_version_id=index_version_id)
        response = await runtime.runner.run(scope, request, actor=actor)
        return reduce_response(response, sources=sources, view_to_doc=view_to_doc)

    return ask
