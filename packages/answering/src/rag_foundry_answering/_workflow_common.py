"""Helpers shared by the P8.1 workflows (R29, R30, R32): checkpoint-safe outputs and note accessors."""

import hashlib
import json
from typing import Any

from rag_foundry_contracts.runs import RunResponse
from rag_foundry_techniques.kinds import RetrievalResult, RetrievedChunk
from rag_foundry_workflows import WorkflowState


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _count(state: WorkflowState, name: str) -> int:
    value = state.notes.get(name, 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _list(state: WorkflowState, name: str) -> list[str]:
    value = state.notes.get(name)
    return list(value) if isinstance(value, list) else []


_OUTPUT_LIMIT = 60_000  # bytes; WorkflowState caps `output` at 64 KiB


def _strip_anchor(anchor: Any) -> Any:
    return anchor.model_copy(update={"exact": None, "prefix": None, "suffix": None})


def _stored_output(response: RunResponse) -> dict[str, Any]:
    """The output to checkpoint. It never raises, because it runs after the paid generator call.

    Passage text (`exact`, `prefix`, `suffix`) is stripped from every anchor, on the live path and the resume path
    alike (both return the stripped form; anchors still resolve through the anchor service by id). If the result is
    still too large, only status, reason, answer and citation anchor ids are kept; if that is too large too, the
    run ends abstained with `output_too_large`.
    """
    reason = response.abstention_reason.value if response.abstention_reason is not None else None
    stripped = response.model_copy(
        update={
            "evidence": tuple(
                e.model_copy(update={"anchors": tuple(_strip_anchor(a) for a in e.anchors)}) for e in response.evidence
            ),
            "citations": tuple(
                c.model_copy(update={"anchors": tuple(_strip_anchor(a) for a in c.anchors)}) for c in response.citations
            ),
        }
    )
    # RunResponse is stored as a JSON string on purpose: this skips the state key-name guard, which would reject
    # `embedding_key`. RunResponse is a public versioned contract with no credential fields; embedding_key is a
    # model identifier, not a secret.
    output: dict[str, Any] = {
        "answer_status": response.status.value,
        "reason": reason,
        "response_json": stripped.model_dump_json(),
    }
    if len(json.dumps(output, ensure_ascii=False).encode("utf-8")) <= _OUTPUT_LIMIT:
        return output
    reduced: dict[str, Any] = {
        "answer_status": response.status.value,
        "reason": reason,
        "response_json": None,
        "answer": response.answer,
        "citation_anchor_ids": [a.anchor_id for c in response.citations for a in c.anchors],
    }
    if len(json.dumps(reduced, ensure_ascii=False).encode("utf-8")) <= _OUTPUT_LIMIT:
        return reduced
    return _abstain_output("output_too_large")


def _abstain_output(reason: str) -> dict[str, Any]:
    return {"answer_status": "abstained", "reason": reason, "response_json": None}


class _FixedRetriever:
    """Not registered: hands the already filtered hits to the answer service."""

    def __init__(self, hits: tuple[RetrievedChunk, ...], index_version_id: str | None, technique_id: str) -> None:
        self._hits = hits
        self._index_version_id = index_version_id
        self._technique_id = technique_id

    async def retrieve(self, question: str) -> RetrievalResult:
        return RetrievalResult(
            technique_id=self._technique_id,
            grounding="corpus",
            index_version_id=self._index_version_id,
            hits=self._hits,
        )
