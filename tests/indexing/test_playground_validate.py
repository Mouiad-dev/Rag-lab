import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from rag_foundry_contracts.pipelines import RetrievalPipelineSpec
from rag_foundry_domain.index_testing import make_new_index_version
from rag_foundry_domain.indexing import IndexState, IndexVersion, embedding_key_for
from rag_foundry_indexing.playground import (
    PLAYGROUND_RERANKERS,
    PLAYGROUND_RETRIEVERS,
    PLAYGROUND_SELECTORS,
    validate_pipeline,
)
from rag_foundry_indexing.retrievers import register_builtin_plugins
from rag_foundry_providers.adapters.ollama import ollama_embedding_profile
from rag_foundry_techniques import TechniqueRegistry, load_catalogue

CATALOGUE = load_catalogue(Path(__file__).resolve().parents[2] / "config/techniques.json")
PROFILE = ollama_embedding_profile()


def _registry(skip: tuple[str, ...] = ()) -> TechniqueRegistry:
    class Partial(TechniqueRegistry):
        def register(self, plugin_cls):
            if plugin_cls.manifest.technique_id in skip:
                return plugin_cls
            return super().register(plugin_cls)

    registry = Partial(CATALOGUE)
    register_builtin_plugins(registry)
    return registry


REGISTRY = _registry()


def _version(*, state=IndexState.READY, chunk_count=10, matching=True, model="bge-m3") -> IndexVersion:
    view = str(uuid.uuid4())
    new = make_new_index_version((view,), dim=1024)
    if matching:
        new = new.model_copy(
            update={
                "embedding_provider": PROFILE.provider,
                "embedding_model": model,
                "embedding_key": embedding_key_for(PROFILE.provider, model, 1024),
            }
        )
    return IndexVersion(
        **new.model_dump(),
        id=str(uuid.uuid4()),
        tenant_id=str(uuid.uuid4()),
        project_id=str(uuid.uuid4()),
        state=state,
        chunk_count=chunk_count,
        created_at=datetime.now(UTC),
        ready_at=None,
    )


def _spec(retriever, selectors=(), reranker=None) -> RetrievalPipelineSpec:
    def ref(item):
        if isinstance(item, str):
            return {"technique_id": item, "config": {}}
        return {"technique_id": item[0], "config": item[1]}

    return RetrievalPipelineSpec.model_validate(
        {
            "schema_version": 1,
            "index_version_id": str(uuid.uuid4()),
            "retriever": ref(retriever),
            "selectors": [ref(s) for s in selectors],
            "reranker": ref(reranker) if reranker else None,
        }
    )


def _run(spec, version=None, registry=REGISTRY, full_text=True, reranker=True):
    return validate_pipeline(
        spec,
        version=version or _version(),
        catalogue=CATALOGUE,
        registry=registry,
        embedding_profile=PROFILE,
        full_text_available=full_text,
        reranker_available=reranker,
    )


def _codes(issues):
    return [(i.code, i.stage) for i in issues]


def test_playground_lists():
    assert PLAYGROUND_RETRIEVERS == ("R02", "R03", "R04", "R06")
    assert PLAYGROUND_SELECTORS == ("R09", "R10")
    assert PLAYGROUND_RERANKERS == ("R19",)


def test_valid_dense_with_selector():
    assert _run(_spec("R02", ["R10"])) == ()


@pytest.mark.parametrize("tid", ["R03", "R04", "R06"])
def test_valid_other_retrievers(tid):
    assert _run(_spec(tid)) == ()


def test_valid_with_reranker():
    assert _run(_spec(("R02", {"k": 5}), reranker="R19")) == ()


def test_unknown_technique_in_every_slot():
    issues = _run(_spec("R99", ["R98"], "R97"))
    assert _codes(issues) == [
        ("unknown_technique", "retriever"),
        ("unknown_technique", "selectors[0]"),
        ("unknown_technique", "reranker"),
    ]


@pytest.mark.parametrize("tid", ["C01", "R14", "R07", "R09", "R10"])
def test_wrong_stage_as_retriever(tid):
    assert _codes(_run(_spec(tid))) == [("wrong_stage", "retriever")]


def test_wrong_stage_as_reranker_and_selector():
    issues = _run(_spec("R02", ["R02"], "R02"))
    assert _codes(issues) == [("wrong_stage", "selectors[0]"), ("wrong_stage", "reranker")]


def test_not_in_playground():
    assert _codes(_run(_spec("R05"))) == [("not_in_playground", "retriever")]
    assert _codes(_run(_spec("R02", reranker="R20"))) == [("not_in_playground", "reranker")]


def test_technique_unavailable_via_registry_without_plugin():
    registry = _registry(skip=("R03",))
    assert _codes(_run(_spec("R03"), registry=registry)) == [("technique_unavailable", "retriever")]
    assert _codes(_run(_spec("R02"), registry=registry)) == []
    registry = _registry(skip=("R10",))
    assert _codes(_run(_spec("R02", ["R10"]), registry=registry)) == [("technique_unavailable", "selectors[0]")]


def test_invalid_config_names_fields_only():
    issues = _run(_spec(("R02", {"k": 999, "secret_value_xyz": 1})))
    assert [i.code for i in issues] == ["invalid_config"]
    assert issues[0].fields == ("k", "unknown_field")
    assert "secret_value_xyz" not in repr(issues)
    assert "999" not in repr(issues)


def test_invalid_selector_config():
    issues = _run(_spec("R02", [("R09", {"k": "x"})]))
    assert _codes(issues) == [("invalid_config", "selectors[0]")]
    assert issues[0].fields == ("k",)


def test_duplicate_selector():
    assert _codes(_run(_spec("R02", ["R10", "R10"]))) == [("duplicate_selector", "selectors[1]")]


@pytest.mark.parametrize("state", [IndexState.BUILDING, IndexState.FAILED])
def test_index_not_ready(state):
    assert _codes(_run(_spec("R03"), version=_version(state=state))) == [("index_not_ready", "retriever")]


def test_incompatible_embedding_different_model_same_dim():
    issues = _run(_spec("R02"), version=_version(model="other-model"))
    assert _codes(issues) == [("incompatible_embedding", "retriever")]
    assert _codes(_run(_spec("R06"), version=_version(model="other-model"))) == [
        ("incompatible_embedding", "retriever")
    ]


def test_incompatible_embedding_test_fixture_version():
    assert _codes(_run(_spec("R02"), version=_version(matching=False))) == [("incompatible_embedding", "retriever")]


def test_lexical_retrievers_ignore_embedding_key():
    assert _run(_spec("R03"), version=_version(matching=False)) == ()


def test_fts_unavailable():
    assert _codes(_run(_spec("R04"), full_text=False)) == [("fts_unavailable", "retriever")]
    assert _codes(_run(_spec(("R06", {"lexical": "R04"})), full_text=False)) == [("fts_unavailable", "retriever")]
    assert _run(_spec("R06"), full_text=False) == ()


def test_lexical_corpus_too_large_r03_config():
    issues = _run(_spec(("R03", {"max_chunks": 10})), version=_version(chunk_count=11))
    assert _codes(issues) == [("lexical_corpus_too_large", "retriever")]
    assert _run(_spec(("R03", {"max_chunks": 10})), version=_version(chunk_count=10)) == ()


def test_lexical_corpus_too_large_hybrid_default():
    issues = _run(_spec("R06"), version=_version(chunk_count=20001))
    assert _codes(issues) == [("lexical_corpus_too_large", "retriever")]
    assert _run(_spec("R06"), version=_version(chunk_count=20000)) == ()
    assert _run(_spec(("R06", {"lexical": "R04"})), version=_version(chunk_count=20001)) == ()


def test_reranker_unavailable():
    assert _codes(_run(_spec("R02", reranker="R19"), reranker=False)) == [("reranker_unavailable", "reranker")]


def test_rerank_too_many_candidates():
    spec = _spec(("R02", {"k": 20}), reranker=("R19", {"max_candidates": 10}))
    assert _codes(_run(spec)) == [("rerank_too_many_candidates", "reranker")]
    spec = _spec(("R02", {"k": 10}), reranker=("R19", {"max_candidates": 10}))
    assert _run(spec) == ()


def test_three_problems_reported_together():
    spec = _spec("R02", ["R10", "R10"], "R19")
    issues = _run(spec, version=_version(model="other-model"), reranker=False)
    assert sorted(i.code for i in issues) == ["duplicate_selector", "incompatible_embedding", "reranker_unavailable"]
