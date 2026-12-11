"""Provider adapters take model dirs and URLs from constructor arguments only, never from the environment."""

from __future__ import annotations

import pytest
from rag_foundry_providers.adapters.searxng import SearxngWebSearch
from rag_foundry_providers.colpali_pages import ColPaliPageEncoder
from rag_foundry_providers.errors import MissingCredentialError
from rag_foundry_providers.sentence_transformers_rerank import SentenceTransformersCrossEncoder
from rag_foundry_providers.sentence_transformers_sparse import SentenceTransformersSparseEncoder
from rag_foundry_providers.sentence_transformers_tokens import SentenceTransformersTokenEncoder


@pytest.fixture(autouse=True)
def _legacy_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    for name in (
        "RAG_RERANK_MODEL_DIR",
        "RAG_SPARSE_MODEL_DIR",
        "RAG_TOKEN_MODEL_DIR",
        "RAG_VISUAL_MODEL_DIR",
        "RAG_VISUAL_BASE_DIR",
    ):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    monkeypatch.setenv("RAG_SEARXNG_URL", "http://localhost:8888")


def test_searxng_ignores_env() -> None:
    with pytest.raises(MissingCredentialError):
        SearxngWebSearch()


def test_reranker_ignores_env() -> None:
    assert SentenceTransformersCrossEncoder()._model_dir is None


def test_sparse_ignores_env() -> None:
    assert SentenceTransformersSparseEncoder()._model_dir is None


def test_token_encoder_ignores_env() -> None:
    assert SentenceTransformersTokenEncoder()._model_dir is None


def test_colpali_ignores_env() -> None:
    encoder = ColPaliPageEncoder()
    assert encoder._model_dir is None
    assert encoder._base_dir is None
