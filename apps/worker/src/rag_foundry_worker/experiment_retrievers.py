"""Product retriever factory for the experiment worker's supported techniques."""

from rag_foundry_indexing import BM25Retriever, DenseRetriever, HybridRetriever
from rag_foundry_providers.ledger import RecordingEmbeddingModel


def make_experiment_retriever_factory(*, scope, index, version, embedder):
    def factory(resolved, config, sinks):
        if resolved.technique_id == "R03":
            return BM25Retriever(config, scope=scope, index_version=version, index=index)
        wrapped = RecordingEmbeddingModel(embedder, sinks.sink("query_embedding"))
        if resolved.technique_id == "R02":
            return DenseRetriever(config, scope=scope, index_version=version, index=index, embedder=wrapped)
        if resolved.technique_id == "R06":
            return HybridRetriever(config, scope=scope, index_version=version, index=index, embedder=wrapped)
        raise ValueError("unsupported experiment technique")

    return factory
