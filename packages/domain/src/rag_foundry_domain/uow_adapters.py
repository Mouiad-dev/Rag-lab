"""Adapters that expose existing repository ports through per-call units of work."""

from typing import Any

from rag_foundry_domain.approvals import ApprovalRequestRepository
from rag_foundry_domain.auth import ApiTokenRepository, AuthAuditRepository, ProjectAuthPolicyRepository
from rag_foundry_domain.controls import ControlsRepository
from rag_foundry_domain.credentials import CredentialRepository
from rag_foundry_domain.experiments import ExperimentRunRepository
from rag_foundry_domain.pipelines import PipelineRepository
from rag_foundry_domain.ports import (
    ChunkVectorReader,
    DocumentRepository,
    EntityGraphStore,
    ExtractionRepository,
    FullTextIndex,
    IndexRepository,
    KnowledgeGraphStore,
    RepresentationStore,
    SummaryTreeStore,
)
from rag_foundry_domain.prompts import PromptTemplateStore
from rag_foundry_domain.run_events import RunEventRepository
from rag_foundry_domain.run_usage import RunUsageRepository
from rag_foundry_domain.settings_store import SettingsOverrideRepository
from rag_foundry_domain.uow import WRITE_METHODS, UnitOfWorkFactory
from rag_foundry_domain.users import RefreshTokenRepository, UserRepository

_PORTS = {
    "documents": DocumentRepository,
    "extractions": ExtractionRepository,
    "indexes": IndexRepository,
    "prompts": PromptTemplateStore,
    "settings": SettingsOverrideRepository,
    "pipelines": PipelineRepository,
    "run_events": RunEventRepository,
    "approvals": ApprovalRequestRepository,
    "experiments": ExperimentRunRepository,
    "run_usage": RunUsageRepository,
    "tokens": ApiTokenRepository,
    "auth_audit": AuthAuditRepository,
    "auth_policies": ProjectAuthPolicyRepository,
    "users": UserRepository,
    "refresh_tokens": RefreshTokenRepository,
    "controls": ControlsRepository,
    "credentials": CredentialRepository,
}


class PerCall:
    def __init__(self, factory: UnitOfWorkFactory, family: str) -> None:
        if family not in WRITE_METHODS:
            raise ValueError("unknown repository family")
        self._factory, self._family = factory, family

    def __getattr__(self, name: str) -> Any:
        writes = WRITE_METHODS[self._family]

        async def invoke(*args: Any, **kwargs: Any) -> Any:
            read_only = name not in writes
            async with self._factory(read_only=read_only) as uow:
                result = await getattr(getattr(uow, self._family), name)(*args, **kwargs)
                if not read_only:
                    await uow.commit()
                return result

        if name.startswith("_"):
            raise AttributeError(name)
        port = _PORTS[self._family]
        if not hasattr(port, name) and not (
            self._family == "indexes"
            and any(
                hasattr(extra, name)
                for extra in (
                    FullTextIndex,
                    ChunkVectorReader,
                    RepresentationStore,
                    EntityGraphStore,
                    SummaryTreeStore,
                    KnowledgeGraphStore,
                )
            )
        ):
            raise AttributeError(name)
        return invoke


def per_call_documents(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "documents")


def per_call_extractions(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "extractions")


def per_call_indexes(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "indexes")


def per_call_prompts(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "prompts")


def per_call_settings(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "settings")


def per_call_pipelines(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "pipelines")


def per_call_experiments(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "experiments")


def per_call_run_usage(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "run_usage")


def per_call_users(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "users")


def per_call_refresh_tokens(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "refresh_tokens")


def per_call_controls(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "controls")


def per_call_credentials(factory: UnitOfWorkFactory) -> PerCall:
    return PerCall(factory, "credentials")
