"""Result of a bounded workflow answer (shared by the P8.1 workflows)."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator
from rag_foundry_contracts.runs import RunResponse

from rag_foundry_answering.multi_answer import MultiSourceAnswer
from rag_foundry_answering.sql_answer import SqlAnswer
from rag_foundry_answering.web_answer import WebAnswer


class WorkflowAnswer(BaseModel):
    """`status` and `reason` use the workflow vocabulary; contract v1.2 abstention reasons stay deferred.

    `response` is corpus evidence and `web` is public-web evidence; they are never merged. `response` is the
    `RunResponse` of the final `AnswerService` call, or None when the workflow stopped before answering. When the
    response was too large to checkpoint, `response` is None, `status` is "answered", and the answer text and the
    cited anchor ids are in `answer` and `citation_anchor_ids` (never in `trace`).
    A public-web result is kept separate from corpus response, answer text, and citation anchors.
    `trace` holds counters, hashes and labels only, never passage text or answer text.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["answered", "abstained", "ungrounded"]
    reason: str | None = None
    response: RunResponse | None = None
    web: WebAnswer | None = None
    sql: SqlAnswer | None = None
    multi: MultiSourceAnswer | None = None
    answer: str | None = None
    citation_anchor_ids: tuple[str, ...] = ()
    workflow_status: str
    exit_reason: str | None = None
    trace: dict[str, Any]

    @model_validator(mode="after")
    def _sql_answer_is_separate(self) -> "WorkflowAnswer":
        if self.sql is not None and (self.web is not None or self.response is not None or self.citation_anchor_ids):
            raise ValueError("sql answers are not corpus evidence: no web, response or citation anchors")
        return self

    @model_validator(mode="after")
    def _multi_answer_is_separate(self) -> "WorkflowAnswer":
        if self.multi is not None and (
            self.web is not None or self.sql is not None or self.response is not None or self.citation_anchor_ids
        ):
            raise ValueError("multi-source answers are exclusive: no web, sql, response or citation anchors")
        return self

    @model_validator(mode="after")
    def _web_answer_is_separate(self) -> "WorkflowAnswer":
        if self.web is not None:
            if self.response is not None or self.citation_anchor_ids or self.answer is not None:
                raise ValueError("web answers cannot include corpus response, answer text, or citation anchors")
            if self.status == "answered" and self.reason != "public_web":
                raise ValueError("answered web results require reason='public_web'")
        elif self.reason == "public_web":
            raise ValueError("reason='public_web' requires a web result")
        return self
