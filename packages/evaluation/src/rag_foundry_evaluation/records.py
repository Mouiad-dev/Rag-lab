"""Summarise a frozen-runner results document into an experiment run record (no invention)."""

from __future__ import annotations

import json

from pydantic import ValidationError
from rag_foundry_domain.experiments import ExperimentTechnique, NewExperimentRun

from .errors import EvaluationError
from .runner import RunConfig, run_id

RESULTS_FORMAT = "rag-foundry.eval-run-results"
RESULTS_FORMAT_VERSION = "1"


def summarize_results(results_json: str, *, recorded_by: str) -> NewExperimentRun:
    """Build a `NewExperimentRun` from `run_experiment` output; `results_json` is kept unchanged."""
    try:
        payload = json.loads(results_json)
    except ValueError:
        raise EvaluationError("results_format_unsupported") from None
    if (
        not isinstance(payload, dict)
        or payload.get("format") != RESULTS_FORMAT
        or payload.get("format_version") != RESULTS_FORMAT_VERSION
    ):
        raise EvaluationError("results_format_unsupported")
    try:
        config = RunConfig.model_validate(payload["config"])
    except (KeyError, ValidationError):
        raise EvaluationError("results_format_unsupported") from None
    if payload.get("run_id") != run_id(config):
        raise EvaluationError("results_run_id_mismatch")
    try:
        return NewExperimentRun(
            run_id=payload["run_id"],
            dataset_id=config.dataset_id,
            dataset_version=config.dataset_version,
            code_version=config.code_version,
            techniques=tuple(
                ExperimentTechnique(label=item.label, technique_id=item.technique_id) for item in config.techniques
            ),
            splits=config.splits,
            results_json=results_json,
            recorded_by=recorded_by,
        )
    except ValidationError:
        raise EvaluationError("results_format_unsupported") from None
