"""Frozen domain records for scout runs and review proposals."""

import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from rag_foundry_domain import Scope


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class SourceRef(_Frozen):
    url: str = Field(max_length=2048)
    retrieved_at: datetime
    kind: Literal["arxiv", "github", "feed", "fixture"]

    @field_validator("url")
    @classmethod
    def _https_absolute_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("url must be an absolute https URL with a host")
        return value

    @field_validator("retrieved_at")
    @classmethod
    def _utc_datetime(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None or value.utcoffset().total_seconds() != 0:
            raise ValueError("retrieved_at must be UTC")
        return value.astimezone(UTC)


class Candidate(_Frozen):
    source: SourceRef
    title: str = Field(max_length=300)
    summary: str = Field(max_length=2000)
    arxiv_id: str | None = None
    doi: str | None = None
    github_repo: str | None = None
    published_at: datetime | None = None
    stars: int | None = Field(default=None, ge=0)

    @field_validator("published_at")
    @classmethod
    def _utc_published(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        offset = value.utcoffset()
        if offset is None or offset.total_seconds() != 0:
            raise ValueError("published_at must be timezone-aware UTC")
        return value.astimezone(UTC)


class Claim(_Frozen):
    text: str = Field(max_length=500)
    source_url: str = Field(max_length=2048)

    @field_validator("source_url")
    @classmethod
    def _has_source_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("source_url must be absolute and include a host")
        return value


class TriageResult(_Frozen):
    relevant: bool
    category: str
    mechanism_summary: str
    nearest_ids: tuple[str, ...] = ()
    novelty: str
    maturity: Literal["paper_only", "code", "production_use"]
    suggested_phase: int = Field(ge=1, le=10)
    confidence: float = Field(ge=0, le=1)
    claims: tuple[Claim, ...] = Field(min_length=1)


class Finding(_Frozen):
    finding_id: str
    scope: Scope
    dry_run: bool
    candidate: Candidate
    outcome: Literal["new", "duplicate", "triaged", "triage_invalid", "not_triaged", "off_topic"]
    near_duplicate: bool
    nearest_ids: tuple[str, ...] = ()
    duplicate_of: str | None = None
    keys: tuple[str, ...] = ()
    keyword_score: int = Field(default=0, ge=0)


class ProposalDraft(_Frozen):
    """Technique catalogue fields proposed for review."""

    id: str
    name: str
    category: str
    family: str
    phase: int = Field(ge=1, le=10)
    roadmap_step: str
    legacy_milestone: str
    status: str
    catalog_status: Literal["proposed"]
    mechanism: str
    acceptance: str
    requirements_note: str
    primary_source: str | None
    date_added: str
    implementation_path: str | None
    evidence_path: str | None
    production_eligible: bool
    design_reference: str | None = None


class Proposal(_Frozen):
    proposal_id: str
    scope: Scope
    finding_id: str
    status: Literal["proposed", "accepted", "rejected", "deferred"]
    draft: ProposalDraft
    claims: tuple[Claim, ...] = Field(min_length=1)
    keys: tuple[str, ...] = ()

    @field_validator("proposal_id")
    @classmethod
    def _proposal_id_format(cls, value: str) -> str:
        if re.fullmatch(r"SP-[0-9a-f]{12}", value) is None:
            raise ValueError("proposal_id must be SP- followed by 12 lowercase hexadecimal characters")
        return value


class DecisionAudit(_Frozen):
    """Who decided a proposal, what, why and when."""

    proposal_id: str
    decision: Literal["accepted", "rejected", "deferred"]
    actor: str
    reason: str | None
    decided_at: datetime


class ScoutUsage(_Frozen):
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    usd: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))


class ScoutReport(_Frozen):
    run_id: str
    scope: Scope
    dry_run: bool
    started_at: datetime
    finished_at: datetime
    stop_reason: str
    counts: dict[str, int]
    caps: dict[str, str | int] = Field(default_factory=dict)
    usage: ScoutUsage
    findings: tuple[Finding, ...] = ()
    proposals: tuple[Proposal, ...] = ()

    @field_validator("stop_reason")
    @classmethod
    def _stop_reason_code(cls, value: str) -> str:
        if re.fullmatch(r"[a-z_]{1,64}", value) is None:
            raise ValueError("stop_reason must be a lowercase code")
        return value

    @model_validator(mode="after")
    def _scope_consistency(self) -> "ScoutReport":
        if any(item.scope != self.scope for item in (*self.findings, *self.proposals)):
            raise ValueError("report items must match report scope")
        return self
