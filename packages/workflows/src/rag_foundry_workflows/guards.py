"""Pure workflow guards: budgets, wall time, no progress. No LangGraph import."""

import re
from decimal import Decimal

from rag_foundry_workflows.state import EvidenceRef, WorkflowLimits, WorkflowState, query_hash

Exit = tuple[str, str]
_REASON_RE = re.compile(r"^[a-z_]{1,64}$")
_MAX_EVIDENCE = 200


def pre_node(state: WorkflowState, limits: WorkflowLimits, *, elapsed_s: float, cancelled: bool) -> Exit | None:
    """Checked before each node. Order: cancelled, steps, time."""
    if cancelled:
        return ("cancelled", "cancelled")
    if state.step >= limits.max_steps:
        return ("budget_exhausted", "steps")
    if elapsed_s >= limits.max_wall_s:
        return ("budget_exhausted", "time")
    return None


def post_node(
    state: WorkflowState,
    *,
    starts_round: bool,
    new_queries: tuple[str, ...] | list[str],
    new_evidence: tuple[EvidenceRef, ...] | list[EvidenceRef],
    progress_check: bool,
    limits: WorkflowLimits,
) -> tuple[WorkflowState, Exit | None]:
    """Apply a node's result: count the step and round, record queries and evidence, detect no progress."""
    round_ = state.round + 1 if starts_round else state.round
    visited = set(state.visited_queries)
    hashes: list[str] = []
    repeated = False
    for text in new_queries:
        digest = query_hash(text)
        if digest in visited:
            repeated = True
        else:
            visited.add(digest)
            hashes.append(digest)
    known = {e.text_sha256 for e in state.evidence}
    fresh: list[EvidenceRef] = []
    for item in new_evidence:
        if item.text_sha256 not in known:
            known.add(item.text_sha256)
            fresh.append(item)
    room = max(0, _MAX_EVIDENCE - len(state.evidence))
    over_cap = len(fresh) > room
    evidence = (*state.evidence, *fresh[:room])

    exit_: Exit | None = None
    if round_ > limits.max_rounds:
        exit_ = ("budget_exhausted", "rounds")
    elif over_cap:
        exit_ = ("budget_exhausted", "evidence")
    elif repeated:
        exit_ = ("no_progress", "repeated_query")
    elif progress_check and not fresh:
        exit_ = ("no_progress", "no_new_evidence")

    updates: dict[str, object] = {
        "step": state.step + 1,
        "round": round_,
        "visited_queries": (*state.visited_queries, *hashes),
        "evidence": evidence,
    }
    if exit_ is not None:
        updates["status"], updates["exit_reason"] = exit_
    new_state = WorkflowState.model_validate({**state.model_dump(), **updates})
    return new_state, exit_


def remaining_budget(state: WorkflowState, limits: WorkflowLimits) -> tuple[Decimal, int]:
    """Remaining USD and model calls, never negative."""
    return (
        max(Decimal(0), limits.max_usd - state.spent_usd),
        max(0, limits.max_model_calls - state.model_calls),
    )


def safe_reason(code: object) -> str:
    """`code` if it is a short snake_case string, else 'node_error'. Never exception text."""
    if isinstance(code, str) and _REASON_RE.match(code):
        return code
    return "node_error"
