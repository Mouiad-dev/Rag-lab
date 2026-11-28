"""Pure prompt, citation, and retrieval gate helpers."""

from rag_foundry_answering.claims import CitationReport as CitationReport
from rag_foundry_answering.claims import validate_citations as validate_citations


def register_builtin_plugins(registry) -> None:
    from rag_foundry_answering.agentic import AgenticRetrievalWorkflow
    from rag_foundry_answering.cag import CagWorkflow
    from rag_foundry_answering.crag import CorrectiveRagWorkflow
    from rag_foundry_answering.multi_agent import MultiAgentWorkflow
    from rag_foundry_answering.multi_source import MultiSourceWorkflow
    from rag_foundry_answering.multihop import MultiHopRetrievalWorkflow
    from rag_foundry_answering.routing import AdaptiveRoutingWorkflow
    from rag_foundry_answering.self_check import PromptSelfCheckWorkflow
    from rag_foundry_answering.self_rag import SelfRagWorkflow
    from rag_foundry_answering.sql_retrieval import SqlRetrievalWorkflow
    from rag_foundry_answering.web_fallback import WebFallbackWorkflow

    registry.register(PromptSelfCheckWorkflow)
    registry.register(CagWorkflow)
    registry.register(CorrectiveRagWorkflow)
    registry.register(SelfRagWorkflow)
    registry.register(AdaptiveRoutingWorkflow)
    registry.register(MultiHopRetrievalWorkflow)
    registry.register(AgenticRetrievalWorkflow)
    registry.register(WebFallbackWorkflow)
    registry.register(SqlRetrievalWorkflow)
    registry.register(MultiSourceWorkflow)
    registry.register(MultiAgentWorkflow)
