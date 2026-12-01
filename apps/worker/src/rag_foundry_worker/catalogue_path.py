"""Locate the technique catalogue for worker entrypoints."""

from __future__ import annotations

from pathlib import Path

from rag_foundry_worker.jobs.ports import JobError


def resolve_catalogue_path(configured: Path | None) -> Path:
    """Return the configured catalogue path, else the source-checkout path when it exists.

    The repo-relative fallback only exists in editable checkouts; installed images must set
    ``RAG_FOUNDRY_TECHNIQUES_CATALOGUE``. Otherwise fail with a stable code.
    """
    if configured is not None:
        return configured
    fallback = Path(__file__).resolve().parents[4] / "config" / "techniques.json"
    if fallback.is_file():
        return fallback
    raise JobError("scout_config_invalid", retryable=False)
