from datetime import UTC, datetime

import pytest
from rag_foundry_domain import Scope
from rag_foundry_scout.memory import InMemoryScoutStore
from rag_foundry_scout.models import (
    Candidate,
    Claim,
    Finding,
    Proposal,
    ProposalDraft,
    ScoutReport,
    ScoutUsage,
    SourceRef,
)
from rag_foundry_scout.ports import DecideOutcome, ScoutStoreError

NOW = datetime(2026, 11, 30, tzinfo=UTC)


def scope(tenant: str = "tenant", project: str = "project") -> Scope:
    return Scope(
        tenant_id="00000000-0000-4000-8000-000000000001"
        if tenant == "tenant"
        else "00000000-0000-4000-8000-000000000002",
        project_id="00000000-0000-4000-8000-000000000003"
        if project == "project"
        else "00000000-0000-4000-8000-000000000004",
    )


def proposal(scope_value: Scope, status: str = "proposed", proposal_id: str = "SP-012345abcdef") -> Proposal:
    draft = ProposalDraft(
        id="technique-example",
        name="Example",
        category="retrieval",
        family="search",
        phase=1,
        roadmap_step="P1",
        legacy_milestone="M1",
        status="active",
        catalog_status="proposed",
        mechanism="Example mechanism",
        acceptance="Example acceptance",
        requirements_note="None",
        primary_source="https://example.org/item",
        date_added="2026-11-30",
        implementation_path=None,
        evidence_path=None,
        production_eligible=False,
    )
    return Proposal(
        proposal_id=proposal_id,
        scope=scope_value,
        finding_id="finding-1",
        status=status,
        draft=draft,
        claims=(Claim(text="Claim", source_url="https://example.org/item"),),
        keys=("doi:10.1/example",),
    )


def report(scope_value: Scope, run_id: str) -> ScoutReport:
    return ScoutReport(
        run_id=run_id,
        scope=scope_value,
        dry_run=False,
        started_at=NOW,
        finished_at=NOW,
        stop_reason="completed",
        counts={},
        usage=ScoutUsage(),
    )


def test_reads_are_scope_filtered_and_finish_is_atomic() -> None:
    store = InMemoryScoutStore()
    a = scope()
    b = scope("other")
    store.create_run(a, "run-1")
    store.finish_run(a, "run-1", report(a, "run-1"), "# report", (), (proposal(a),), {"doi:10.1/example": "finding-1"})

    assert store.get_run(a, "run-1") is not None
    assert store.list_proposals(b) == ()
    assert store.list_runs(b) == ()
    assert store.seen_keys(b) == {}
    assert store.rejected_keys(b) == {}
    assert store.seen_keys(a) == {"doi:10.1/example": "finding-1"}


def test_dry_run_never_records_seen_keys() -> None:
    store = InMemoryScoutStore()
    a = scope()
    dry_report = report(a, "dry")
    dry_report = dry_report.model_copy(update={"dry_run": True})
    store.create_run(a, "dry")
    with pytest.raises(ValueError):
        store.finish_run(a, "dry", dry_report, "", (), (), {"key": "finding"})
    store.finish_run(a, "dry", dry_report, "", (), (), {})
    assert store.seen_keys(a) == {}


def test_decision_transitions_and_rejected_keys() -> None:
    store = InMemoryScoutStore()
    a = scope()
    store.create_run(a, "run-1")
    store.finish_run(a, "run-1", report(a, "run-1"), "", (), (proposal(a),), {})

    with pytest.raises(ValueError):
        store.decide(a, "SP-012345abcdef", "rejected", None, "reviewer", NOW)
    assert store.decide(a, "missing", "accepted", None, "reviewer", NOW) == DecideOutcome.NOT_FOUND
    assert store.decide(a, "SP-012345abcdef", "rejected", "duplicate", "reviewer", NOW) == DecideOutcome.OK
    assert store.rejected_keys(a) == {"doi:10.1/example": "SP-012345abcdef"}
    assert store.decide(a, "SP-012345abcdef", "accepted", None, "reviewer", NOW) == DecideOutcome.ALREADY_DECIDED


def test_decide_lost_race_and_every_outcome() -> None:
    store = InMemoryScoutStore()
    a = scope()
    pid = "SP-012345abcdef"
    store.create_run(a, "run-1")
    store.finish_run(a, "run-1", report(a, "run-1"), "", (), (proposal(a),), {})
    assert store.decide(a, "missing", "accepted", None, "r", NOW, expected_status="proposed") == DecideOutcome.NOT_FOUND
    # Stale read: the caller saw "deferred" but the proposal is still "proposed".
    assert store.decide(a, pid, "accepted", None, "r", NOW, expected_status="deferred") == DecideOutcome.LOST_RACE
    assert store.list_proposals(a, "proposed")[0].proposal_id == pid
    assert store.decide(a, pid, "deferred", None, "r", NOW, expected_status="proposed") == DecideOutcome.OK
    assert store.decide(a, pid, "accepted", None, "r", NOW, expected_status="proposed") == DecideOutcome.LOST_RACE
    assert store.decide(a, pid, "accepted", None, "r", NOW, expected_status="deferred") == DecideOutcome.OK
    # A terminal status wins over a mismatching expected_status.
    assert store.decide(a, pid, "rejected", "x", "r", NOW, expected_status="proposed") == DecideOutcome.ALREADY_DECIDED


def test_decide_respects_scope() -> None:
    store = InMemoryScoutStore()
    a = scope()
    b = scope("other")
    store.create_run(a, "run-1")
    store.finish_run(a, "run-1", report(a, "run-1"), "", (), (proposal(a),), {})
    assert store.decide(b, "SP-012345abcdef", "accepted", None, "r", NOW) == DecideOutcome.NOT_FOUND
    assert [p.status for p in store.list_proposals(a)] == ["proposed"]
    assert store.decision_audit(a, "SP-012345abcdef") is None


def test_decision_audit_is_stored() -> None:
    store = InMemoryScoutStore()
    a = scope()
    store.create_run(a, "run-1")
    store.finish_run(a, "run-1", report(a, "run-1"), "", (), (proposal(a),), {})
    store.decide(a, "SP-012345abcdef", "rejected", "duplicate", "reviewer", NOW)
    audit = store.decision_audit(a, "SP-012345abcdef")
    assert audit is not None
    assert (audit.actor, audit.reason, audit.decided_at, audit.decision) == ("reviewer", "duplicate", NOW, "rejected")
    assert store.decision_audit(scope("other"), "SP-012345abcdef") is None


def test_finish_run_refuses_unknown_scope_and_double_finish() -> None:
    store = InMemoryScoutStore()
    a = scope()
    b = scope("other")
    with pytest.raises(ScoutStoreError) as error:
        store.finish_run(a, "nope", report(a, "nope"), "", (), (), {})
    assert error.value.code == "run_not_found"
    store.create_run(a, "run-1")
    with pytest.raises(ScoutStoreError) as error:
        store.finish_run(b, "run-1", report(b, "run-1"), "", (), (), {})
    assert error.value.code == "run_not_found"
    store.finish_run(a, "run-1", report(a, "run-1"), "", (), (proposal(a),), {})
    with pytest.raises(ScoutStoreError) as error:
        store.finish_run(a, "run-1", report(a, "run-1"), "", (), (), {})
    assert error.value.code == "run_already_finished"
    assert len(store.list_proposals(a)) == 1


def test_finish_run_checks_finding_dry_run_flag() -> None:
    store = InMemoryScoutStore()
    a = scope()
    source = SourceRef(url="https://example.org", retrieved_at=NOW, kind="fixture")
    finding = Finding(
        finding_id="f1",
        scope=a,
        dry_run=True,
        candidate=Candidate(source=source, title="t", summary="s"),
        outcome="new",
        near_duplicate=False,
    )
    store.create_run(a, "run-1")
    with pytest.raises(ScoutStoreError) as error:
        store.finish_run(a, "run-1", report(a, "run-1"), "", (finding,), (), {})
    assert error.value.code == "dry_run_mismatch"
    assert store.get_run(a, "run-1") is None


def test_deferred_proposal_can_be_decided_again() -> None:
    store = InMemoryScoutStore()
    a = scope()
    store.create_run(a, "run-1")
    store.finish_run(a, "run-1", report(a, "run-1"), "", (), (proposal(a),), {})
    assert store.decide(a, "SP-012345abcdef", "deferred", None, "reviewer", NOW) == DecideOutcome.OK
    assert store.decide(a, "SP-012345abcdef", "accepted", None, "reviewer", NOW) == DecideOutcome.OK
