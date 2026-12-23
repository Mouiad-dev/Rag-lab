from decimal import Decimal

import pytest
from rag_foundry_answering.cost_estimate import estimate_answer_run
from rag_foundry_domain.prompts import PromptTemplate, prompt_sha256
from rag_foundry_providers.budget import worst_case_chat_tokens
from rag_foundry_providers.capabilities import Capabilities, ModelKind, ModelProfile
from rag_foundry_providers.messages import ChatRequest


def _profile(
    *, local: bool, kind: ModelKind = ModelKind.CHAT, rated: bool = True, output_rated: bool = True
) -> ModelProfile:
    capabilities = Capabilities(local=local, embedding_dim=4 if kind is ModelKind.EMBEDDING else None)
    return ModelProfile(
        id=("local" if local else "paid") + ("-embed" if kind is ModelKind.EMBEDDING else "-chat"),
        provider="test-local" if local else "test-paid",
        model="m",
        kind=kind,
        capabilities=capabilities,
        cost_per_mtok_in=Decimal("10") if rated else None,
        cost_per_mtok_out=Decimal("20") if rated and output_rated and kind is ModelKind.CHAT else None,
    )


def _template(template_id: str, purpose: str, text: str) -> PromptTemplate:
    family, version = template_id.rsplit("-v", 1)
    return PromptTemplate(
        id=template_id,
        family=family,
        version=int(version),
        purpose=purpose,
        system_text=text,
        content_sha256=prompt_sha256(text),
    )


GROUNDED = _template("grounded-v1", "grounded", "Use [S1] and INSUFFICIENT_EVIDENCE")
UNGROUNDED = _template("plain-v1", "ungrounded", "Answer the question")


def _estimate(**overrides):
    values = {
        "technique_id": "R02",
        "question": "hello",
        "chat_profile": _profile(local=True),
        "embed_profile": _profile(local=True, kind=ModelKind.EMBEDDING),
        "grounded": GROUNDED,
        "ungrounded": UNGROUNDED,
        "k": 3,
        "max_evidence_chars": 40,
        "longest_chunk_chars": 20,
        "max_output_tokens": 64,
        "max_attempts": 1,
    }
    values.update(overrides)
    return estimate_answer_run(**values)


def test_local_chat_and_embedding_have_zero_cost():
    estimate = _estimate()
    assert all(step.max_usd == Decimal(0) for step in estimate.steps)
    assert estimate.total_max_usd == Decimal(0)
    assert estimate.paid_steps == 0


def test_paid_chat_generating_matches_hand_computation_and_total():
    paid = _profile(local=False)
    estimate = _estimate(chat_profile=paid, embed_profile=_profile(local=False, kind=ModelKind.EMBEDDING))
    generating = estimate.step("generating")
    assert generating is not None
    request = ChatRequest(
        messages=generating_request_messages(estimate, "hello"),
        max_output_tokens=64,
    )
    input_tokens, output_tokens = worst_case_chat_tokens(request, None)
    expected = (
        Decimal(input_tokens) * paid.cost_per_mtok_in + Decimal(output_tokens) * paid.cost_per_mtok_out
    ) / Decimal(1_000_000)
    assert generating.max_usd == expected
    assert estimate.total_max_usd == estimate.step("understanding").max_usd + generating.max_usd


def generating_request_messages(estimate, question):
    # Rebuild the same deterministic prompt shape so the expected amount is independent of the estimator value.
    from rag_foundry_answering.prompt import build_grounded_request

    nonce = "0" * 16
    if nonce in question:
        nonce = "1" * 16
    request = build_grounded_request(
        GROUNDED,
        question,
        [("S1", "x" * 160), ("S2", ""), ("S3", "")],
        nonce=nonce,
        max_output_tokens=64,
        temperature=None,
    )
    return request.messages


def test_missing_output_rate_makes_generating_and_total_unknown():
    estimate = _estimate(chat_profile=_profile(local=False, output_rated=False))
    assert estimate.step("generating").max_usd is None
    assert estimate.total_max_usd is None


def test_r01_omits_understanding_and_picking():
    estimate = _estimate(technique_id="R01")
    assert [step.step for step in estimate.steps] == ["retrieving", "generating", "checking_citations"]


def test_arabic_question_has_larger_byte_bound_than_ascii_same_codepoint_length():
    ascii_question = "a" * 12
    arabic_question = "\u0645" * 12
    ascii_bound = _estimate(question=ascii_question).step("understanding").max_input_tokens
    arabic_bound = _estimate(question=arabic_question).step("understanding").max_input_tokens
    assert arabic_bound > ascii_bound


def test_longest_chunk_increases_grounded_generation_bound():
    baseline = _estimate(longest_chunk_chars=40).step("generating").max_input_tokens
    longer = _estimate(longest_chunk_chars=80).step("generating").max_input_tokens
    assert longer > baseline


def test_attempt_count_multiplies_each_model_step():
    paid = {
        "chat_profile": _profile(local=False),
        "embed_profile": _profile(local=False, kind=ModelKind.EMBEDDING),
    }
    once_run = _estimate(**paid)
    twice_run = _estimate(max_attempts=2, **paid)
    for name in ("generating", "understanding"):
        once = once_run.step(name)
        twice = twice_run.step(name)
        assert once.max_usd > 0
        assert twice.max_input_tokens == once.max_input_tokens * 2
        assert twice.max_usd == once.max_usd * 2
    assert twice_run.step("generating").max_output_tokens == once_run.step("generating").max_output_tokens * 2
    assert twice_run.total_max_usd == once_run.total_max_usd * 2


def test_nonce_collision_in_question_uses_another_nonce():
    estimate = _estimate(question="prefix " + "0" * 16 + " suffix")
    assert estimate.step("generating").max_input_tokens is not None


def test_all_nonces_in_question_raises():
    question = " ".join(f"{value:x}" * 16 for value in range(16))
    with pytest.raises(ValueError, match="no free nonce"):
        _estimate(question=question)


def test_embed_profile_without_input_rate_gives_unknown_cost():
    estimate = _estimate(embed_profile=_profile(local=False, kind=ModelKind.EMBEDDING, rated=False))
    assert estimate.step("understanding").max_usd is None
    assert estimate.total_max_usd is None


@pytest.mark.parametrize(
    "override",
    [{"k": 0}, {"max_evidence_chars": -1}, {"longest_chunk_chars": -1}, {"max_attempts": 0}],
)
def test_invalid_bounds_raise(override):
    with pytest.raises(ValueError):
        _estimate(**override)
