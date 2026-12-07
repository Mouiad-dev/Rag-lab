"""Interfaces and transport records for scout sources and persistence."""

import re
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, field_validator
from rag_foundry_domain import Scope

from rag_foundry_scout.models import Candidate, DecisionAudit, Finding, Proposal, ScoutReport, ScoutUsage

ProposalStatus = Literal["proposed", "accepted", "rejected", "deferred"]
RunStatus = Literal["missing", "running", "finished", "failed"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class FetchBatch(_Frozen):
    items: tuple[Candidate, ...] = ()
    error_codes: tuple[str, ...] = ()

    @field_validator("error_codes")
    @classmethod
    def _codes_only(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(re.fullmatch(r"[a-z_]{1,64}", code) is None for code in values):
            raise ValueError("error_codes must contain lowercase machine codes")
        return values


@runtime_checkable
class Fetcher(Protocol):
    async def fetch(self, since: datetime, limit: int) -> FetchBatch: ...


class DecideOutcome(StrEnum):
    OK = "ok"
    NOT_FOUND = "not_found"
    ALREADY_DECIDED = "already_decided"
    LOST_RACE = "lost_race"


class ScoutStoreError(ValueError):
    """Store refusal with a stable machine code (`^[a-z_]{1,64}$`), never free text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@runtime_checkable
class ScoutStore(Protocol):
    async def create_run(self, scope: Scope, run_id: str) -> None: ...

    async def finish_run(
        self,
        scope: Scope,
        run_id: str,
        report: ScoutReport,
        markdown: str,
        findings: tuple[Finding, ...],
        proposals: tuple[Proposal, ...],
        seen_keys: Mapping[str, str],
    ) -> None:
        """Atomically store one run. Raises ScoutStoreError with code `run_not_found` (no create_run for this
        scope and run_id), `run_already_finished`, or `dry_run_mismatch` (a finding's dry_run differs from the
        report's)."""
        ...

    async def run_status(self, scope: Scope, run_id: str) -> tuple[RunStatus, ScoutUsage | None]:
        """Status of one run in this scope (`missing` for an unknown id or another scope) and its last stored
        usage (checkpointed while running, final once closed; None when nothing was stored). `failed` is a run
        closed with stop_reason `failed`; every other closed run (completed, capped, cancelled) is `finished`."""
        ...

    async def reopen_failed_run(self, scope: Scope, run_id: str) -> bool:
        """Set a `failed` run back to `running` for a retry, dropping the findings it stored and its report.
        Returns False (and changes nothing) for any other status, another scope or an unknown id."""
        ...

    async def checkpoint_usage(
        self,
        scope: Scope,
        run_id: str,
        usage: ScoutUsage,
        *,
        replaces: Decimal | None = None,
        writer: str | None = None,
    ) -> None:
        """Overwrite the stored usage of a `running` run in this scope only when `usage.usd` is not lower than the
        stored value (raising writes are open to any attempt). Each write is tagged with `writer`, the attempt that
        made it. A write that lowers the total is accepted only when `replaces` equals the stored value AND the
        stored writer equals `writer`, so one attempt may settle its own pending upper bound down to the real
        spend and a stale attempt can never lower a newer attempt's total.
        A no-op for any other status."""
        ...

    async def seen_keys(self, scope: Scope) -> Mapping[str, str]: ...

    async def rejected_keys(self, scope: Scope) -> Mapping[str, str]: ...

    async def list_runs(self, scope: Scope) -> tuple[ScoutReport, ...]: ...

    async def get_run(self, scope: Scope, run_id: str) -> ScoutReport | None: ...

    async def get_run_markdown(self, scope: Scope, run_id: str) -> str | None: ...

    async def list_proposals(self, scope: Scope, status: str | None = None) -> tuple[Proposal, ...]: ...

    async def decide(
        self,
        scope: Scope,
        proposal_id: str,
        decision: str,
        reason: str | None,
        actor: str,
        now: datetime,
        *,
        expected_status: ProposalStatus | None = None,
    ) -> DecideOutcome:
        """Compare-and-set the proposal status inside one critical section.

        Outcomes, checked in this order: `not_found` (unknown id in this scope); `already_decided` (status is
        accepted or rejected, always wins); `lost_race` (`expected_status` is given and differs from the current
        non-terminal status, so the caller decided from a stale read); otherwise `ok`. With
        `expected_status=None` any of proposed/deferred may be decided.
        """
        ...

    async def decision_audit(self, scope: Scope, proposal_id: str) -> DecisionAudit | None: ...
