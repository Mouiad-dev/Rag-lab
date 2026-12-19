"""Accuracy overview response contract."""

from datetime import datetime
from typing import Literal

from rag_foundry_contracts.source import _Model

ACCURACY_CONTRACT_VERSION = "1.0"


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
    verdict: Literal["not_found", "error", "found_late"]
    first_relevant_rank: int | None


class AccuracyTestView(_Model):
    experiment_id: str
    recorded_at: datetime
    recorded_by: str
    dataset_id: str
    dataset_version: str
    split: str
    techniques: list[TechniqueScoreView]
    review: list[ReviewRowView]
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
    contract_version: Literal["1.0"] = ACCURACY_CONTRACT_VERSION
    latest: AccuracyTestView | None
    trend: list[TrendPointView]
    unreadable: int
