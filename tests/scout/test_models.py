from datetime import UTC, datetime, timedelta, timezone

import pytest
from rag_foundry_domain import Scope
from rag_foundry_scout.models import Candidate, Claim, Proposal, ProposalDraft, SourceRef


def test_claim_requires_source_url() -> None:
    with pytest.raises(ValueError):
        Claim.model_validate({"text": "A sourced claim"}, strict=True)


def test_proposal_id_format() -> None:
    scope = Scope(tenant_id="00000000-0000-4000-8000-000000000001", project_id="00000000-0000-4000-8000-000000000003")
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
    claim = Claim(text="Claim", source_url="https://example.org/item")
    with pytest.raises(ValueError):
        Proposal(
            proposal_id="SP-short",
            scope=scope,
            finding_id="finding-1",
            status="proposed",
            draft=draft,
            claims=(claim,),
        )
    proposal = Proposal(
        proposal_id="SP-012345abcdef",
        scope=scope,
        finding_id="finding-1",
        status="proposed",
        draft=draft,
        claims=(claim,),
    )
    assert proposal.proposal_id == "SP-012345abcdef"


def test_source_ref_requires_https_and_utc() -> None:
    with pytest.raises(ValueError):
        SourceRef(url="http://example.org", retrieved_at=datetime.now(UTC), kind="feed")


def test_non_utc_and_naive_datetimes_are_rejected() -> None:
    plus_two = timezone(timedelta(hours=2))
    with pytest.raises(ValueError):
        SourceRef(url="https://example.org", retrieved_at=datetime(2026, 11, 30, tzinfo=plus_two), kind="feed")
    source = SourceRef(url="https://example.org", retrieved_at=datetime(2026, 11, 30, tzinfo=UTC), kind="feed")
    for published in (datetime(2026, 11, 30), datetime(2026, 11, 30, tzinfo=plus_two)):
        with pytest.raises(ValueError):
            Candidate(source=source, title="t", summary="s", published_at=published)
    ok = Candidate(source=source, title="t", summary="s", published_at=datetime(2026, 11, 30, tzinfo=UTC))
    assert ok.published_at == datetime(2026, 11, 30, tzinfo=UTC)


def test_proposal_id_rejects_uppercase_hex() -> None:
    scope = Scope(tenant_id="00000000-0000-4000-8000-000000000001", project_id="00000000-0000-4000-8000-000000000003")
    draft = _draft()
    claim = Claim(text="Claim", source_url="https://example.org/item")
    with pytest.raises(ValueError):
        Proposal(
            proposal_id="SP-012345ABCDEF", scope=scope, finding_id="f", status="proposed", draft=draft, claims=(claim,)
        )


def _draft() -> ProposalDraft:
    return ProposalDraft(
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
        primary_source=None,
        date_added="2026-11-30",
        implementation_path=None,
        evidence_path=None,
        production_eligible=False,
    )
