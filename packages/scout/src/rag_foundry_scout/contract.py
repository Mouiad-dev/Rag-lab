"""Behaviour checks shared by ScoutStore implementations."""

from collections.abc import Callable
from datetime import UTC, datetime

from rag_foundry_domain import Scope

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

_NOW = datetime(2026, 11, 30, tzinfo=UTC)
_RUNS = tuple(f"00000000-0000-4000-8000-{index:012d}" for index in range(101, 109))


def _scope(other: bool = False) -> Scope:
    return Scope(
        tenant_id=f"00000000-0000-4000-8000-00000000000{2 if other else 1}",
        project_id=f"00000000-0000-4000-8000-00000000000{4 if other else 3}",
    )


def _report(scope: Scope, run_id: str, *, dry_run: bool = False) -> ScoutReport:
    return ScoutReport(
        run_id=run_id,
        scope=scope,
        dry_run=dry_run,
        started_at=_NOW,
        finished_at=_NOW,
        stop_reason="completed",
        counts={},
        usage=ScoutUsage(),
    )


def _proposal(
    scope: Scope,
    *,
    keys: tuple[str, ...] = ("doi:10.1/example",),
    proposal_id: str = "SP-012345abcdef",
    finding_id: str = "finding-1",
) -> Proposal:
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
        mechanism="Example",
        acceptance="Example",
        requirements_note="None",
        primary_source="https://example.org/item",
        date_added="2026-11-30",
        implementation_path=None,
        evidence_path=None,
        production_eligible=False,
    )
    return Proposal(
        proposal_id=proposal_id,
        scope=scope,
        finding_id=finding_id,
        status="proposed",
        draft=draft,
        claims=(Claim(text="Claim", source_url="https://example.org/item"),),
        keys=keys,
    )


def _finding(scope: Scope, finding_id: str = "finding-1", keys: tuple[str, ...] = ("doi:10.1/example",)) -> Finding:
    source = SourceRef(url="https://example.org/item", retrieved_at=_NOW, kind="fixture")
    return Finding(
        finding_id=finding_id,
        scope=scope,
        dry_run=False,
        candidate=Candidate(source=source, title="Example", summary="Example"),
        outcome="triaged",
        near_duplicate=True,
        nearest_ids=("near-1",),
        keys=keys,
    )


async def check_store(store_factory: Callable[[], object]) -> None:
    """Run the shared behavioural contract, raising AssertionError on a mismatch."""
    store = store_factory()
    a, b = _scope(), _scope(True)
    p = _proposal(a)
    run_id = _RUNS[0]
    await store.create_run(a, run_id)
    await store.finish_run(
        a, run_id, _report(a, run_id), "# report", (_finding(a),), (p,), {"doi:10.1/example": "finding-1"}
    )
    assert await store.get_run(a, run_id) == _report(a, run_id)
    assert await store.list_runs(b) == () and await store.get_run(b, run_id) is None
    assert await store.get_run_markdown(a, run_id) == "# report"
    assert await store.get_run_markdown(b, run_id) is None
    assert await store.list_proposals(b) == () and await store.seen_keys(b) == {} and await store.rejected_keys(b) == {}
    assert await store.seen_keys(a) == {"doi:10.1/example": "finding-1"}
    try:
        await store.finish_run(b, run_id, _report(b, run_id), "", (), (), {})
    except ScoutStoreError as exc:
        assert exc.code == "run_not_found"
    else:
        raise AssertionError("finish_run accepted a run from another scope")
    try:
        await store.decide(a, p.proposal_id, "rejected", None, "r", _NOW)
    except ScoutStoreError:
        raise
    except ValueError:
        pass
    else:
        raise AssertionError("decide accepted rejection without a reason")
    assert await store.decide(b, p.proposal_id, "accepted", None, "r", _NOW) == DecideOutcome.NOT_FOUND
    assert [x.proposal_id for x in await store.list_proposals(a, "proposed")] == [p.proposal_id]
    assert await store.decision_audit(b, p.proposal_id) is None
    assert (
        await store.decide(a, "missing", "accepted", None, "r", _NOW, expected_status="proposed")
        == DecideOutcome.NOT_FOUND
    )
    assert (
        await store.decide(a, p.proposal_id, "accepted", None, "r", _NOW, expected_status="deferred")
        == DecideOutcome.LOST_RACE
    )
    assert (await store.list_proposals(a, "proposed"))[0].proposal_id == p.proposal_id
    assert (
        await store.decide(a, p.proposal_id, "deferred", None, "r", _NOW, expected_status="proposed")
        == DecideOutcome.OK
    )
    assert (
        await store.decide(a, p.proposal_id, "accepted", None, "r", _NOW, expected_status="proposed")
        == DecideOutcome.LOST_RACE
    )
    assert (
        await store.decide(a, p.proposal_id, "accepted", None, "r", _NOW, expected_status="deferred")
        == DecideOutcome.OK
    )
    assert (
        await store.decide(a, p.proposal_id, "rejected", "x", "r", _NOW, expected_status="proposed")
        == DecideOutcome.ALREADY_DECIDED
    )

    absent = store
    try:
        await absent.finish_run(
            a,
            "00000000-0000-4000-8000-000000000199",
            _report(a, "00000000-0000-4000-8000-000000000199"),
            "",
            (),
            (),
            {},
        )
    except ScoutStoreError as exc:
        assert exc.code == "run_not_found"
    else:
        raise AssertionError("finish_run accepted an unknown run")
    await absent.create_run(a, _RUNS[1])
    await absent.finish_run(a, _RUNS[1], _report(a, _RUNS[1]), "", (), (), {})
    extra = _proposal(a, keys=(), proposal_id="SP-aaaaaaaaaaaa", finding_id="finding-9")
    try:
        await absent.finish_run(a, _RUNS[1], _report(a, _RUNS[1]), "", (_finding(a, "finding-9", ()),), (extra,), {})
    except ScoutStoreError as exc:
        assert exc.code == "run_already_finished"
    else:
        raise AssertionError("finish_run accepted a second finish")
    assert len(await store.list_proposals(a)) == 1

    mismatch = store
    source = SourceRef(url="https://example.org", retrieved_at=_NOW, kind="fixture")
    finding = Finding(
        finding_id="f1",
        scope=a,
        dry_run=True,
        candidate=Candidate(source=source, title="t", summary="s"),
        outcome="new",
        near_duplicate=False,
    )
    await mismatch.create_run(a, _RUNS[2])
    try:
        await mismatch.finish_run(a, _RUNS[2], _report(a, _RUNS[2]), "", (finding,), (), {})
    except ScoutStoreError as exc:
        assert exc.code == "dry_run_mismatch" and await mismatch.get_run(a, _RUNS[2]) is None
    else:
        raise AssertionError("finish_run accepted a mismatched finding")

    dry = store
    await dry.create_run(a, _RUNS[3])
    try:
        await dry.finish_run(a, _RUNS[3], _report(a, _RUNS[3], dry_run=True), "", (), (), {"key": "finding"})
    except ScoutStoreError:
        raise
    except ValueError:
        pass
    else:
        raise AssertionError("dry run persisted seen keys")
    await dry.finish_run(a, _RUNS[3], _report(a, _RUNS[3], dry_run=True), "", (), (), {})
    assert "key" not in await dry.seen_keys(a)

    reject = store
    await reject.create_run(a, _RUNS[4])
    rejected_proposal = _proposal(a, keys=("missing-seen-key",), proposal_id="SP-fedcba987654", finding_id="finding-2")
    await reject.finish_run(
        a, _RUNS[4], _report(a, _RUNS[4]), "", (_finding(a, "finding-2"),), (rejected_proposal,), {}
    )
    assert (
        await reject.decide(a, rejected_proposal.proposal_id, "rejected", "duplicate", "reviewer", _NOW)
        == DecideOutcome.OK
    )
    assert await reject.rejected_keys(a) == {"missing-seen-key": rejected_proposal.proposal_id}
    assert "missing-seen-key" not in await reject.seen_keys(a)

    first = store
    for run_id, finding_id in ((_RUNS[5], "finding-first"), (_RUNS[6], "finding-second")):
        await first.create_run(a, run_id)
        await first.finish_run(
            a,
            run_id,
            _report(a, run_id),
            "",
            (_finding(a, finding_id, ("shared-key",)),),
            (),
            {"shared-key": finding_id},
        )
    assert (await first.seen_keys(a))["shared-key"] == "finding-first"

    # A key rejected before any run saw it is still recorded as seen by a later run (first finder wins).
    await store.create_run(a, _RUNS[7])
    await store.finish_run(
        a,
        _RUNS[7],
        _report(a, _RUNS[7]),
        "",
        (_finding(a, "finding-late", ("missing-seen-key",)),),
        (),
        {"missing-seen-key": "finding-late"},
    )
    assert (await store.seen_keys(a))["missing-seen-key"] == "finding-late"
    assert (await store.rejected_keys(a))["missing-seen-key"] == rejected_proposal.proposal_id

    # Run status and usage checkpoints: scoped, overwritten while running, frozen once finished.
    from decimal import Decimal

    run = "00000000-0000-4000-8000-000000000150"
    assert await store.run_status(a, run) == ("missing", None)
    await store.create_run(a, run)
    assert await store.run_status(a, run) == ("running", None)
    await store.checkpoint_usage(a, run, ScoutUsage(input_tokens=1, output_tokens=2, usd=Decimal("0.5")))
    await store.checkpoint_usage(a, run, ScoutUsage(input_tokens=3, output_tokens=4, usd=Decimal("0.75")))
    status, usage = await store.run_status(a, run)
    assert status == "running" and usage is not None and usage.usd == Decimal("0.75") and usage.input_tokens == 3
    assert await store.run_status(b, run) == ("missing", None)
    await store.checkpoint_usage(b, run, ScoutUsage(usd=Decimal("9")))
    assert (await store.run_status(a, run))[1] == usage
    await store.finish_run(a, run, _report(a, run), "", (), (), {})
    await store.checkpoint_usage(a, run, ScoutUsage(usd=Decimal("9")))
    status, usage = await store.run_status(a, run)
    assert status == "finished" and usage == ScoutUsage()

    # A stale attempt never lowers the stored fire total.
    mono = "00000000-0000-4000-8000-000000000151"
    await store.create_run(a, mono)
    await store.checkpoint_usage(a, mono, ScoutUsage(input_tokens=5, usd=Decimal("2")))
    await store.checkpoint_usage(a, mono, ScoutUsage(input_tokens=1, usd=Decimal("1")))
    assert (await store.run_status(a, mono))[1] == ScoutUsage(input_tokens=5, usd=Decimal("2"))
    await store.checkpoint_usage(a, mono, ScoutUsage(input_tokens=6, usd=Decimal("2")), writer="w1")
    assert (await store.run_status(a, mono))[1] == ScoutUsage(input_tokens=6, usd=Decimal("2"))

    # A failed run reports `failed`, reopens only in its own scope and drops its findings, then finishes again.
    failed = "00000000-0000-4000-8000-000000000152"
    assert await store.reopen_failed_run(a, failed) is False
    await store.create_run(a, failed)
    assert await store.reopen_failed_run(a, failed) is False  # still running
    failed_report = _report(a, failed).model_copy(update={"stop_reason": "failed"})
    await store.finish_run(a, failed, failed_report, "", (_finding(a, "finding-failed", ()),), (), {})
    assert (await store.run_status(a, failed))[0] == "failed"
    assert await store.reopen_failed_run(b, failed) is False
    assert (await store.run_status(a, failed))[0] == "failed"
    assert await store.reopen_failed_run(a, failed) is True
    assert (await store.run_status(a, failed))[0] == "running" and await store.get_run(a, failed) is None
    await store.finish_run(a, failed, _report(a, failed), "", (_finding(a, "finding-failed", ()),), (), {})
    assert (await store.run_status(a, failed))[0] == "finished"
    assert await store.reopen_failed_run(a, failed) is False

    # The writer of the current value may settle it down (pending upper bound -> real spend); nobody else may.
    await store.checkpoint_usage(
        a, mono, ScoutUsage(input_tokens=7, usd=Decimal("1.5")), replaces=Decimal("1"), writer="w1"
    )
    assert (await store.run_status(a, mono))[1] == ScoutUsage(input_tokens=6, usd=Decimal("2"))
    await store.checkpoint_usage(
        a, mono, ScoutUsage(input_tokens=7, usd=Decimal("1.5")), replaces=Decimal("2"), writer="other"
    )
    assert (await store.run_status(a, mono))[1] == ScoutUsage(input_tokens=6, usd=Decimal("2"))
    await store.checkpoint_usage(
        a, mono, ScoutUsage(input_tokens=7, usd=Decimal("1.5")), replaces=Decimal("2"), writer="w1"
    )
    assert (await store.run_status(a, mono))[1] == ScoutUsage(input_tokens=7, usd=Decimal("1.5"))

    # Attempt A pre-call -> attempt B pre-call (same value) -> A post-call (replaces=cap) must be refused.
    stale = "00000000-0000-4000-8000-000000000153"
    cap = Decimal("2")
    await store.create_run(a, stale)
    await store.checkpoint_usage(a, stale, ScoutUsage(usd=cap), replaces=Decimal("0"), writer="A")
    await store.checkpoint_usage(a, stale, ScoutUsage(usd=cap), replaces=Decimal("0"), writer="B")
    await store.checkpoint_usage(a, stale, ScoutUsage(usd=Decimal("0.5")), replaces=cap, writer="A")
    assert (await store.run_status(a, stale))[1] == ScoutUsage(usd=cap)
    await store.checkpoint_usage(a, stale, ScoutUsage(usd=Decimal("0.5")), replaces=cap, writer="B")
    assert (await store.run_status(a, stale))[1] == ScoutUsage(usd=Decimal("0.5"))
