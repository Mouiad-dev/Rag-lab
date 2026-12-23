"""Pure upper bounds for one answer run (ADR-0036 D1)."""

from dataclasses import dataclass
from decimal import Decimal

from rag_foundry_contracts.run_events import StageName
from rag_foundry_domain.prompts import PromptTemplate
from rag_foundry_providers.budget import (
    worst_case_chat_cost,
    worst_case_chat_tokens,
    worst_case_embed_cost,
    worst_case_embed_tokens,
)
from rag_foundry_providers.capabilities import ModelProfile
from rag_foundry_providers.errors import UnboundedCostError
from rag_foundry_providers.messages import ChatRequest

from rag_foundry_answering.prompt import build_grounded_request, build_ungrounded_request

_ZERO = Decimal(0)


@dataclass(frozen=True)
class StepEstimate:
    step: StageName
    model_profile_id: str | None
    provider: str | None
    local: bool | None
    max_input_tokens: int | None
    max_output_tokens: int | None
    max_usd: Decimal | None


@dataclass(frozen=True)
class RunEstimate:
    steps: tuple[StepEstimate, ...]
    total_max_usd: Decimal | None
    paid_steps: int

    def step(self, name: StageName) -> StepEstimate | None:
        return next((item for item in self.steps if item.step == name), None)


def _nonce(question: str) -> str:
    for value in range(16):
        candidate = f"{value:x}" * 16
        if candidate not in question:
            return candidate
    raise ValueError("no free nonce")


def _chat_step(
    name: StageName,
    profile: ModelProfile,
    request: ChatRequest,
    max_attempts: int,
) -> StepEstimate:
    input_tokens, output_tokens = worst_case_chat_tokens(request, None)
    cost: Decimal | None
    try:
        cost = worst_case_chat_cost(profile, request, None) * max_attempts
    except UnboundedCostError:
        cost = None
    return StepEstimate(
        step=name,
        model_profile_id=profile.id,
        provider=profile.provider,
        local=profile.capabilities.local,
        max_input_tokens=input_tokens * max_attempts,
        max_output_tokens=output_tokens * max_attempts,
        max_usd=cost,
    )


def _embedding_step(name: StageName, profile: ModelProfile, question: str, max_attempts: int) -> StepEstimate:
    texts = (question,)
    input_tokens = worst_case_embed_tokens(texts)
    try:
        cost = worst_case_embed_cost(profile, texts) * max_attempts
    except UnboundedCostError:
        cost = None
    return StepEstimate(
        step=name,
        model_profile_id=profile.id,
        provider=profile.provider,
        local=profile.capabilities.local,
        max_input_tokens=input_tokens * max_attempts,
        max_output_tokens=None,
        max_usd=cost,
    )


def _deterministic(name: StageName) -> StepEstimate:
    return StepEstimate(name, None, None, None, None, None, _ZERO)


def estimate_answer_run(
    *,
    technique_id: str,
    question: str,
    chat_profile: ModelProfile,
    embed_profile: ModelProfile,
    grounded: PromptTemplate,
    ungrounded: PromptTemplate,
    k: int,
    max_evidence_chars: int,
    longest_chunk_chars: int,
    max_output_tokens: int,
    max_attempts: int,
) -> RunEstimate:
    """Estimate stage bounds without I/O or model calls."""
    if technique_id not in ("R01", "R02"):
        raise ValueError("technique_id must be R01 or R02")
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    if k < 1:
        raise ValueError("k must be >= 1")
    if max_evidence_chars < 0 or longest_chunk_chars < 0:
        raise ValueError("evidence character bounds must be >= 0")
    nonce = _nonce(question)
    if technique_id == "R02":
        evidence = [
            (f"S{index}", "x" * (4 * max(max_evidence_chars, longest_chunk_chars)) if index == 1 else "")
            for index in range(1, k + 1)
        ]
        generate_request = build_grounded_request(
            grounded,
            question,
            evidence,
            nonce=nonce,
            max_output_tokens=max_output_tokens,
            temperature=None,
        )
        steps = (
            _embedding_step("understanding", embed_profile, question, max_attempts),
            _deterministic("retrieving"),
            _deterministic("picking"),
            _chat_step("generating", chat_profile, generate_request, max_attempts),
            _deterministic("checking_citations"),
        )
    else:
        generate_request = build_ungrounded_request(
            ungrounded,
            question,
            nonce=nonce,
            max_output_tokens=max_output_tokens,
            temperature=None,
        )
        steps = (
            _deterministic("retrieving"),
            _chat_step("generating", chat_profile, generate_request, max_attempts),
            _deterministic("checking_citations"),
        )
    total = (
        None
        if any(step.max_usd is None for step in steps)
        else sum((step.max_usd for step in steps if step.max_usd is not None), _ZERO)
    )
    return RunEstimate(steps, total, sum(step.local is False for step in steps))
