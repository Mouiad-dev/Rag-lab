import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from rag_foundry_domain import Scope
from rag_foundry_scout.dedup import dedup
from rag_foundry_scout.models import Candidate, SourceRef
from rag_foundry_scout.normalize import keys_for, keys_for_url
from rag_foundry_techniques.catalogue import load_catalogue

NOW = datetime(2026, 11, 30, tzinfo=UTC)
CATALOGUE = load_catalogue(Path("config/techniques.json"))
SCOPE = Scope(tenant_id="11111111-1111-4111-8111-111111111111", project_id="22222222-2222-4222-8222-222222222222")


def run_dedup(candidates, seen=None, rejected=None, *, run_id="run-1", dry_run=False, scope=SCOPE, **kwargs):
    return asyncio.run(
        dedup(
            candidates,
            CATALOGUE,
            seen or {},
            rejected or {},
            scope=scope,
            run_id=run_id,
            dry_run=dry_run,
            threshold=kwargs.pop("threshold", 0.8),
            **kwargs,
        )
    )


def candidate(title: str, url: str = "https://example.org/item", **identifiers: str) -> Candidate:
    return Candidate(
        source=SourceRef(url=url, retrieved_at=NOW, kind="fixture"),
        title=title,
        summary="A short summary.",
        **identifiers,
    )


def test_url_and_identifier_keys() -> None:
    assert keys_for_url("https://WWW.Example.org/a/?utm_source=x&b=2#part") == frozenset(
        {"url:https://example.org/a?b=2"}
    )
    assert keys_for_url("https://arxiv.org/pdf/2401.12345v2.pdf") == frozenset({"arxiv:2401.12345"})
    assert "doi:10.1000/abc" in keys_for(candidate("Paper", doi="HTTPS://DOI.ORG/10.1000/ABC"))
    assert "gh:owner/repo" in keys_for(candidate("Repo", github_repo="https://www.github.com/Owner/Repo.git"))


def test_title_is_nfkc_casefolded_punctuation_dropped_and_unicode_safe() -> None:
    left = candidate("Fullwidth\u060c   Paper!")
    right = candidate("fullwidth paper")
    assert next(key for key in keys_for(left) if key.startswith("title:")) == next(
        key for key in keys_for(right) if key.startswith("title:")
    )
    arabic = candidate("\u0625\u0637\u0627\u0631\u064c \u0644\u0644\u0628\u062d\u062b")
    assert any(key.startswith("title:") for key in keys_for(arabic))


class FakeEmbedder:
    async def embed(self, texts, *, input_type="document"):
        assert input_type == "document"
        # Scripted vectors make candidate 0 identical to every catalogue vector.
        vectors = tuple((1.0, 0.0) for _ in texts)
        return type("Embedding", (), {"vectors": vectors})()


def test_catalogue_duplicate_uses_real_primary_source_and_precedence() -> None:
    entry = next(item for item in CATALOGUE.entries if item.primary_source is not None)
    exact = candidate("Candidate title", url=entry.primary_source)
    result = run_dedup(
        [exact], {next(iter(keys_for(exact))): "old-finding"}, {next(iter(keys_for(exact))): "proposal"}
    ).findings
    assert result[0].outcome == "duplicate"
    assert result[0].duplicate_of == entry.id


def test_rejected_seen_and_batch_duplicates() -> None:
    first = candidate("Batch title", url="https://example.org/first")
    second = candidate("Batch title", url="https://example.org/second")
    rejected = candidate("Rejected", url="https://example.org/rejected")
    seen = candidate("Seen", url="https://example.org/seen")
    result = run_dedup(
        [first, second, rejected, seen],
        {"url:https://example.org/seen": "f-seen"},
        {"url:https://example.org/rejected": "SP-012345abcdef"},
    ).findings
    assert result[0].outcome == "new"
    assert result[1].duplicate_of == f"batch:{result[0].finding_id}"
    assert result[2].duplicate_of == "rejected:SP-012345abcdef"
    assert result[3].duplicate_of == "finding:f-seen"


def test_near_duplicate_is_flagged_and_remains_new() -> None:
    outcome = run_dedup([candidate("Similar")], embedder=FakeEmbedder(), threshold=0.9)
    result = outcome.findings
    assert outcome.near_dup == "done"
    assert result[0].outcome == "new"
    assert result[0].near_duplicate is True
    assert result[0].nearest_ids == tuple(sorted(CATALOGUE.ids())[:3])


def test_dry_run_only_key_does_not_skip_candidate() -> None:
    item = candidate("Dry run", url="https://example.org/dry-run")
    dry_finding = run_dedup([item], dry_run=True).findings[0]
    assert set(dry_finding.keys) & set(keys_for(item))
    # Store seen_keys omits dry-run findings; a dry-run-only key is not supplied here.
    result = run_dedup([item]).findings
    assert result[0].outcome == "new"


def _label_candidate(value: str, row: int, side: str) -> Candidate:
    unique_url = f"https://synthetic.example/{row}-{side}-{quote(value, safe='')}"
    host = (urlsplit(value).hostname or "").removeprefix("www.")
    kwargs = {}
    if value.lower().startswith(("10.", "doi:")) or host == "doi.org":
        kwargs["doi"] = value
        title = f"synthetic paper {row} {side}"
    elif host == "github.com" or ("/" in value and not value.startswith("https://")):
        kwargs["github_repo"] = value
        title = f"synthetic repository {row} {side}"
    elif value.startswith("https://"):
        unique_url = value
        title = f"synthetic source {row} {side}"
    else:
        title = value
    return candidate(title, url=unique_url, **kwargs)


def test_synthetic_labelled_pairs_have_perfect_precision_and_recall() -> None:
    fixture = json.loads(Path("tests/scout/fixtures/dedup_labelled.json").read_text(encoding="utf-8"))
    true_positive = false_positive = false_negative = 0
    for index, pair in enumerate(fixture["pairs"]):
        left = _label_candidate(pair["left"], index, "left")
        right = _label_candidate(pair["right"], index, "right")
        predicted = bool(keys_for(left) & keys_for(right))
        expected = pair["duplicate"]
        true_positive += predicted and expected
        false_positive += predicted and not expected
        false_negative += not predicted and expected
    precision = true_positive / (true_positive + false_positive)
    recall = true_positive / (true_positive + false_negative)
    print(f"synthetic fixture precision={precision:.1f} recall={recall:.1f}")
    assert precision == 1.0
    assert recall == 1.0


def test_findings_carry_passed_scope_dry_run_and_skipped_near_dup() -> None:
    other = Scope(tenant_id="33333333-3333-4333-8333-333333333333", project_id="44444444-4444-4444-8444-444444444444")
    outcome = run_dedup([candidate("Scoped")], scope=other, dry_run=True)
    assert outcome.near_dup == "skipped"
    assert outcome.findings[0].scope == other
    assert outcome.findings[0].dry_run is True
    assert run_dedup([candidate("Scoped")]).findings[0].dry_run is False


def test_finding_ids_are_unique_per_candidate_and_run() -> None:
    twin = candidate("Twin", url="https://example.org/twin")
    first = run_dedup([twin, twin]).findings
    assert first[0].finding_id != first[1].finding_id
    assert first[1].duplicate_of == f"batch:{first[0].finding_id}"
    second = run_dedup([twin, twin], run_id="run-2").findings
    assert second[0].finding_id != first[0].finding_id


def test_doi_url_catalogue_entry_matches_doi_candidate() -> None:
    entry = next(item for item in CATALOGUE.entries if item.primary_source == "https://doi.org/10.1145/290941.291025")
    assert "doi:10.1145/290941.291025" in keys_for_url(entry.primary_source)
    item = candidate("Some DOI paper", url="https://example.org/doi-paper", doi="10.1145/290941.291025")
    result = run_dedup([item]).findings[0]
    assert result.outcome == "duplicate"
    assert result.duplicate_of == entry.id
