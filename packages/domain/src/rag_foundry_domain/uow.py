"""Task-owned transaction boundary. One UoW per task, never shared or nested; exit without commit rolls back.

In a read-only UoW, commit() and every write method raise RuntimeError("read-only unit of work").
No model call or object-store I/O may happen while a UoW is open.
"""

from collections.abc import Mapping
from typing import Protocol

from rag_foundry_domain.approvals import ApprovalRequestRepository
from rag_foundry_domain.auth import ApiTokenRepository, AuthAuditRepository, ProjectAuthPolicyRepository
from rag_foundry_domain.controls import ControlsRepository
from rag_foundry_domain.credentials import CredentialRepository
from rag_foundry_domain.experiments import ExperimentRunRepository
from rag_foundry_domain.page_sets import PageSetRepository
from rag_foundry_domain.pipelines import PipelineRepository
from rag_foundry_domain.ports import DocumentRepository, ExtractionRepository, IndexRepository
from rag_foundry_domain.prompts import PromptTemplateStore
from rag_foundry_domain.run_events import RunEventRepository
from rag_foundry_domain.run_usage import RunUsageRepository
from rag_foundry_domain.settings_store import SettingsOverrideRepository
from rag_foundry_domain.users import RefreshTokenRepository, UserRepository

WRITE_METHODS: Mapping[str, frozenset[str]] = {
    "documents": frozenset({"create_document_or_get", "add_version_or_get"}),
    "extractions": frozenset({"create_view_or_get"}),
    "page_sets": frozenset({"create_or_get"}),
    "indexes": frozenset(
        {
            "create_index_version",
            "add_chunks",
            "add_sparse",
            "add_representations",
            "add_entity_graph",
            "add_summary_tree",
            "add_knowledge_graph",
            "mark_ready",
            "mark_failed",
        }
    ),
    "prompts": frozenset({"create", "activate"}),
    "settings": frozenset({"append"}),
    "pipelines": frozenset({"create", "add_revision", "delete"}),
    "run_events": frozenset({"append"}),
    "approvals": frozenset({"create", "decide"}),
    "experiments": frozenset({"record"}),
    "run_usage": frozenset({"record", "purge_before"}),
    "tokens": frozenset({"create", "revoke"}),
    "auth_audit": frozenset({"append"}),
    "auth_policies": frozenset({"set"}),
    "users": frozenset({"create", "set_password", "replace_hash", "set_disabled", "update_profile", "record_login"}),
    "refresh_tokens": frozenset({"create", "mark_used", "revoke_family", "revoke_user"}),
    "controls": frozenset({"set_project", "clear_project", "set_user", "clear_user"}),
    "credentials": frozenset({"insert", "update", "delete", "append_audit", "rotate_row"}),
}


class UnitOfWork(Protocol):
    documents: DocumentRepository
    extractions: ExtractionRepository
    page_sets: PageSetRepository
    indexes: IndexRepository
    prompts: PromptTemplateStore
    settings: SettingsOverrideRepository
    pipelines: PipelineRepository
    run_events: RunEventRepository
    approvals: ApprovalRequestRepository
    experiments: ExperimentRunRepository
    run_usage: RunUsageRepository
    tokens: ApiTokenRepository
    auth_audit: AuthAuditRepository
    auth_policies: ProjectAuthPolicyRepository
    users: UserRepository
    refresh_tokens: RefreshTokenRepository
    controls: ControlsRepository
    credentials: CredentialRepository
    read_only: bool

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...

    async def __aenter__(self) -> "UnitOfWork": ...

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self, *, read_only: bool = False) -> UnitOfWork: ...
