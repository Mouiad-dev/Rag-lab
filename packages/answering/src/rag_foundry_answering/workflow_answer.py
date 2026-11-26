"""Result of a bounded workflow answer (shared by the P8.1 workflows)."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from rag_foundry_contracts.runs import RunResponse


class WorkflowAnswer(BaseModel):
    """`status` and `reason` use the workflow vocabulary; contract v1.2 abstention reasons stay deferred.

    `response` is the `RunResponse` of the final `AnswerService` call, or None when the workflow stopped before
    answering. When the response was too large to checkpoint, `response` is None, `status` is "answered", and the
    answer text and the cited anchor ids are in `answer` and `citation_anchor_ids` (never in `trace`).
    `trace` holds counters, hashes and labels only, never passage text or answer text.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["answered", "abstained", "ungrounded"]
    reason: str | None = None
    response: RunResponse | None = None
    answer: str | None = None
    citation_anchor_ids: tuple[str, ...] = ()
    workflow_status: str
    exit_reason: str | None = None
    trace: dict[str, Any]
