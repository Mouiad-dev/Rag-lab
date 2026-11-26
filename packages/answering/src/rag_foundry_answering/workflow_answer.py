"""Result of a bounded workflow answer (shared by the P8.1 workflows)."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from rag_foundry_contracts.runs import RunResponse


class WorkflowAnswer(BaseModel):
    """`status` and `reason` use the workflow vocabulary; contract v1.2 abstention reasons stay deferred.

    `response` is the `RunResponse` of the final `AnswerService` call, or None when the workflow stopped before
    answering. `trace` holds counters, hashes and labels only, never passage text.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["answered", "abstained", "ungrounded"]
    reason: str | None = None
    response: RunResponse | None = None
    workflow_status: str
    exit_reason: str | None = None
    trace: dict[str, Any]
