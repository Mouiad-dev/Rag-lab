import asyncio
from datetime import UTC, datetime

from rag_foundry_domain import Scope
from rag_foundry_scout.contract import check_store
from rag_foundry_scout.memory import InMemoryScoutStore
from rag_foundry_scout.models import Claim, Proposal, ProposalDraft

NOW = datetime(2026, 11, 30, tzinfo=UTC)


def scope() -> Scope:
    return Scope(tenant_id="00000000-0000-4000-8000-000000000001", project_id="00000000-0000-4000-8000-000000000003")


def proposal() -> Proposal:
    return Proposal(
        proposal_id="SP-012345abcdef",
        scope=scope(),
        finding_id="finding-1",
        status="proposed",
        draft=ProposalDraft(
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
        ),
        claims=(Claim(text="Claim", source_url="https://example.org/item"),),
        keys=("doi:10.1/example",),
    )


def test_store_contract() -> None:
    asyncio.run(check_store(InMemoryScoutStore))


def test_decision_audit_is_stored() -> None:
    async def scenario():
        store = InMemoryScoutStore()
        from rag_foundry_scout.contract import _report

        await store.create_run(scope(), "run-1")
        await store.finish_run(scope(), "run-1", _report(scope(), "run-1"), "", (), (proposal(),), {})
        await store.decide(scope(), "SP-012345abcdef", "rejected", "duplicate", "reviewer", NOW)
        return await store.decision_audit(scope(), "SP-012345abcdef")

    audit = asyncio.run(scenario())
    assert audit is not None
    assert (audit.actor, audit.reason, audit.decided_at, audit.decision) == ("reviewer", "duplicate", NOW, "rejected")
