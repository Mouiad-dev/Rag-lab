"""Locate the technique catalogue for API and worker entrypoints."""

from __future__ import annotations

from pathlib import Path

from rag_foundry_techniques.errors import CatalogueError


def resolve_catalogue_path(configured: Path | None) -> Path:
    """Return the configured catalogue path, else the source-checkout path when it exists.

    The repo-relative fallback only exists in editable checkouts; installed images must set
    ``RAG_FOUNDRY_TECHNIQUES_CATALOGUE``. Otherwise fail with ``CatalogueError``.
    """
    if configured is not None:
        return configured
    fallback = Path(__file__).resolve().parents[4] / "config" / "techniques.json"
    if fallback.is_file():
        return fallback
    raise CatalogueError("catalogue_not_found")
