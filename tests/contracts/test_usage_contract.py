import pytest
from pydantic import ValidationError
from rag_foundry_contracts import USAGE_CONTRACT_VERSION, RunEstimateView, StepEstimateView


def test_usage_contract_round_trip():
    view = RunEstimateView(
        contract_version=USAGE_CONTRACT_VERSION,
        steps=(
            StepEstimateView(
                step="generating",
                model_profile_id="chat-main",
                provider="local",
                local=True,
                max_input_tokens=25,
                max_output_tokens=64,
                max_usd="0",
            ),
        ),
        total_max_usd="0",
        paid_steps=0,
        monthly_cap_usd="25.00",
        blocked_by_cap=False,
    )
    assert RunEstimateView.model_validate_json(view.model_dump_json()) == view


@pytest.mark.parametrize("amount", ["-1", "1e-5"])
def test_invalid_total_usd_is_rejected(amount):
    with pytest.raises(ValidationError):
        RunEstimateView(
            steps=(),
            total_max_usd=amount,
            paid_steps=0,
            monthly_cap_usd=None,
            blocked_by_cap=False,
        )
