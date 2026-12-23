"""Accuracy overview response contract."""

from datetime import datetime
from typing import Literal

from rag_foundry_contracts.run_events import UsdString
from rag_foundry_contracts.source import _Model

ACCURACY_CONTRACT_VERSION = "1.3"


class TechniqueScoreView(_Model):
    label: str
    technique_id: str
    n_cases: int
    n_answerable: int
    n_errors: int
    hit_rate_at_5: float | None
    recall_at_5: float | None
    ndcg_at_5: float | None
    mrr: float | None


class ReviewRowView(_Model):
    case_id: str
    technique_label: str
    verdict: Literal[
        "not_found",
        "error",
        "found_late",
        "answer_failed",
        "should_decline",
        "declined",
        "withheld",
        "answer_not_backed",
        "source_wrong",
    ]
    first_relevant_rank: int | None


class AnswerCheckView(_Model):
    """How many questions stand behind each answer score. Null on a test that checked search only."""

    technique_id: str
    answer_model: str
    judge_model: str
    n_questions: int
    n_not_run: int
    n_errors: int
    n_answered: int
    n_withheld: int
    n_judged: int
    n_too_long: int
    n_citations: int
    n_unanswerable: int
    n_unanswerable_total: int


class AccuracyTestView(_Model):
    experiment_id: str
    recorded_at: datetime
    recorded_by: str
    dataset_id: str
    dataset_version: str
    split: str
    techniques: list[TechniqueScoreView]
    review: list[ReviewRowView]
    answers: AnswerCheckView | None
    faithfulness: float | None
    citation_accuracy: float | None
    abstention_correctness: float | None
    ttft_ms: float | None
    end_to_end_ms: float | None


class TrendPointView(_Model):
    experiment_id: str
    recorded_at: datetime
    technique_label: str
    hit_rate_at_5: float | None


class AccuracyOverviewView(_Model):
    contract_version: Literal["1.3"] = ACCURACY_CONTRACT_VERSION
    latest: AccuracyTestView | None
    trend: list[TrendPointView]
    unreadable: int


class TestSetView(_Model):
    dataset_id: str
    dataset_version: str
    description: str
    n_questions: int
    languages: tuple[str, ...]


class TestRunRequest(_Model):
    __test__ = False

    dataset_id: str
    index_version_id: str


class TestRunStart(TestRunRequest):
    confirmed_total_max_usd: UsdString | None = None


class TestRunEstimateView(_Model):
    contract_version: Literal["1.3"] = ACCURACY_CONTRACT_VERSION
    dataset_id: str
    dataset_version: str
    index_version_id: str
    technique_id: str
    n_questions: int
    embedding_profile_id: str
    local: bool
    total_max_usd: UsdString | None
    monthly_cap_usd: UsdString | None
    blocked_reason: Literal["paid_calls_off", "cost_unbounded", "monthly_cap_reached", "test_runs_local_only"] | None
