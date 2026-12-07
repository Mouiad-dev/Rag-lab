"""Scope-filtered, process-local implementation of the scout store port."""

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from threading import RLock

from rag_foundry_domain import Scope

from rag_foundry_scout.models import DecisionAudit, Finding, Proposal, ScoutReport, ScoutUsage
from rag_foundry_scout.ports import DecideOutcome, ProposalStatus, RunStatus, ScoutStoreError


def _scope_key(scope: Scope) -> tuple[str, str]:
    return scope.tenant_id, scope.project_id


class InMemoryScoutStore:
    def __init__(self) -> None:
        self._lock = RLock()
        self._runs: dict[tuple[tuple[str, str], str], ScoutReport | None] = {}
        self._running_usage: dict[tuple[tuple[str, str], str], ScoutUsage] = {}
        self._running_writer: dict[tuple[tuple[str, str], str], str | None] = {}
        self._markdown: dict[tuple[tuple[str, str], str], str] = {}
        self._findings: dict[tuple[str, str], list[Finding]] = {}
        self._run_findings: dict[tuple[tuple[str, str], str], set[str]] = {}
        self._proposals: dict[tuple[tuple[str, str], str], Proposal] = {}
        self._seen: dict[tuple[str, str], dict[str, str]] = {}
        self._rejected: dict[tuple[str, str], dict[str, str]] = {}
        self._audits: dict[tuple[tuple[str, str], str], DecisionAudit] = {}

    async def create_run(self, scope: Scope, run_id: str) -> None:
        with self._lock:
            self._runs[(_scope_key(scope), run_id)] = None

    async def run_status(self, scope: Scope, run_id: str) -> tuple[RunStatus, ScoutUsage | None]:
        key = (_scope_key(scope), run_id)
        with self._lock:
            if key not in self._runs:
                return "missing", None
            report = self._runs[key]
            if report is None:
                return "running", self._running_usage.get(key)
            return ("failed" if report.stop_reason == "failed" else "finished"), report.usage

    async def reopen_failed_run(self, scope: Scope, run_id: str) -> bool:
        scope_key = _scope_key(scope)
        key = (scope_key, run_id)
        with self._lock:
            report = self._runs.get(key)
            if report is None or report.stop_reason != "failed":
                return False
            dropped = self._run_findings.pop(key, set())
            self._findings[scope_key] = [f for f in self._findings.get(scope_key, []) if f.finding_id not in dropped]
            self._runs[key] = None
            self._markdown.pop(key, None)
            self._running_usage[key] = report.usage
            self._running_writer.pop(key, None)
            return True

    async def checkpoint_usage(
        self,
        scope: Scope,
        run_id: str,
        usage: ScoutUsage,
        *,
        replaces: Decimal | None = None,
        writer: str | None = None,
    ) -> None:
        key = (_scope_key(scope), run_id)
        with self._lock:
            if key in self._runs and self._runs[key] is None:
                stored = self._running_usage.get(key)
                own = writer is not None and self._running_writer.get(key) == writer
                if (
                    stored is None
                    or usage.usd >= stored.usd
                    or (replaces is not None and stored.usd == replaces and own)
                ):
                    self._running_usage[key] = usage
                    self._running_writer[key] = writer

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
        """Store a created run once. Raises ScoutStoreError `run_not_found`, `run_already_finished` or
        `dry_run_mismatch`; other inconsistent input raises ValueError. Nothing is stored on failure."""
        scope_key = _scope_key(scope)
        if report.scope != scope or report.run_id != run_id:
            raise ValueError("report scope and run_id must match finish_run")
        if any(item.scope != scope for item in (*findings, *proposals)):
            raise ValueError("all run items must match scope")
        if any(finding.dry_run != report.dry_run for finding in findings):
            raise ScoutStoreError("dry_run_mismatch")
        if report.dry_run and (proposals or seen_keys):
            raise ValueError("dry runs cannot persist proposals or seen keys")
        with self._lock:
            if (scope_key, run_id) not in self._runs:
                raise ScoutStoreError("run_not_found")
            if self._runs[(scope_key, run_id)] is not None:
                raise ScoutStoreError("run_already_finished")
            self._runs[(scope_key, run_id)] = report
            self._markdown[(scope_key, run_id)] = markdown
            self._findings.setdefault(scope_key, []).extend(findings)
            self._run_findings[(scope_key, run_id)] = {finding.finding_id for finding in findings}
            for proposal in proposals:
                self._proposals[(scope_key, proposal.proposal_id)] = proposal
            seen = self._seen.setdefault(scope_key, {})
            for seen_key, finding_id in seen_keys.items():
                seen.setdefault(seen_key, finding_id)  # first finder wins

    async def seen_keys(self, scope: Scope) -> Mapping[str, str]:
        with self._lock:
            return dict(self._seen.get(_scope_key(scope), {}))

    async def rejected_keys(self, scope: Scope) -> Mapping[str, str]:
        with self._lock:
            return dict(self._rejected.get(_scope_key(scope), {}))

    async def list_runs(self, scope: Scope) -> tuple[ScoutReport, ...]:
        scope_key = _scope_key(scope)
        with self._lock:
            return tuple(report for (key, _), report in self._runs.items() if key == scope_key and report is not None)

    async def get_run(self, scope: Scope, run_id: str) -> ScoutReport | None:
        with self._lock:
            return self._runs.get((_scope_key(scope), run_id))

    async def get_run_markdown(self, scope: Scope, run_id: str) -> str | None:
        with self._lock:
            return self._markdown.get((_scope_key(scope), run_id))

    async def list_proposals(self, scope: Scope, status: str | None = None) -> tuple[Proposal, ...]:
        scope_key = _scope_key(scope)
        with self._lock:
            proposals = (proposal for (key, _), proposal in self._proposals.items() if key == scope_key)
            return tuple(proposal for proposal in proposals if status is None or proposal.status == status)

    async def decision_audit(self, scope: Scope, proposal_id: str) -> DecisionAudit | None:
        """Latest decision record for a proposal in this scope (a deferred proposal keeps its last decision)."""
        with self._lock:
            return self._audits.get((_scope_key(scope), proposal_id))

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
        """Compare-and-set under one lock; see the port docstring for outcome precedence."""
        if decision not in {"accepted", "rejected", "deferred"}:
            raise ValueError("decision must be accepted, rejected or deferred")
        if decision == "rejected" and not (reason and reason.strip()):
            raise ValueError("rejecting a proposal requires a reason")
        key = (_scope_key(scope), proposal_id)
        with self._lock:
            proposal = self._proposals.get(key)
            if proposal is None:
                return DecideOutcome.NOT_FOUND
            if proposal.status in {"accepted", "rejected"}:
                return DecideOutcome.ALREADY_DECIDED
            if expected_status is not None and proposal.status != expected_status:
                return DecideOutcome.LOST_RACE
            self._proposals[key] = proposal.model_copy(update={"status": decision})
            self._audits[key] = DecisionAudit(
                proposal_id=proposal_id, decision=decision, actor=actor, reason=reason, decided_at=now
            )
            if decision == "rejected":
                self._rejected.setdefault(_scope_key(scope), {}).update(
                    {candidate_key: proposal_id for candidate_key in proposal.keys}
                )
            return DecideOutcome.OK
