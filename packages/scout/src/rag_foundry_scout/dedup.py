"""Exact and embedding-based deduplication for scout candidates."""

import hashlib
import math
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict
from rag_foundry_domain import Scope
from rag_foundry_providers.ports import EmbeddingModel
from rag_foundry_techniques.catalogue import Catalogue

from rag_foundry_scout.models import Candidate, Finding
from rag_foundry_scout.normalize import keys_for, keys_for_url


class DedupResult(BaseModel):
    """Findings in candidate order plus whether the embedding near-duplicate pass ran."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    findings: tuple[Finding, ...]
    near_dup: Literal["done", "skipped"]


def _finding_id(scope: Scope, run_id: str, index: int, keys: frozenset[str]) -> str:
    material = "\n".join([str(scope.tenant_id), str(scope.project_id), run_id, str(index), *sorted(keys)])
    return f"finding-{hashlib.sha256(material.encode('utf-8')).hexdigest()[:16]}"


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        raise ValueError("embedding dimensions do not match")
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return sum(a * b for a, b in zip(left, right, strict=True)) / (left_norm * right_norm)


async def dedup(
    candidates: Sequence[Candidate],
    catalogue: Catalogue,
    seen_keys: Mapping[str, str],
    rejected_keys: Mapping[str, str],
    *,
    scope: Scope,
    run_id: str,
    dry_run: bool,
    embedder: EmbeddingModel | None = None,
    threshold: float,
) -> DedupResult:
    """Classify exact and near duplicates and return findings carrying `scope` and `dry_run`.

    Each finding id is unique per candidate and run (hash of scope, `run_id`, batch index and keys);
    `batch:<id>` references point at the first finding of the batch with a shared key.

    `seen_keys` is the store's persisted map and excludes dry-run findings. A key that exists
    only on a dry-run finding must therefore be omitted from this mapping and cannot suppress
    this candidate. `near_dup` is "skipped" when no embedder was given, or the catalogue or
    candidate list is empty; otherwise "done".
    """
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("threshold must be between zero and one")

    catalogue_keys: dict[str, str] = {}
    for entry in catalogue.entries:
        for key in keys_for_url(entry.primary_source):
            catalogue_keys.setdefault(key, entry.id)

    candidate_keys = [keys_for(candidate) for candidate in candidates]
    batch_keys: dict[str, str] = {}
    exact_matches: list[str | None] = []
    ids = [_finding_id(scope, run_id, index, keys) for index, keys in enumerate(candidate_keys)]
    for index, keys in enumerate(candidate_keys):
        match: str | None = None
        for key in sorted(keys):
            if key in catalogue_keys:
                match = catalogue_keys[key]
                break
        if match is None:
            for key in sorted(keys):
                if key in rejected_keys:
                    match = f"rejected:{rejected_keys[key]}"
                    break
        if match is None:
            for key in sorted(keys):
                if key in seen_keys:
                    match = f"finding:{seen_keys[key]}"
                    break
        if match is None:
            for key in sorted(keys):
                if key in batch_keys:
                    match = f"batch:{batch_keys[key]}"
                    break
        exact_matches.append(match)
        if match is None:
            for key in keys:
                batch_keys.setdefault(key, ids[index])

    nearest: list[tuple[bool, tuple[str, ...]]] = [(False, ()) for _ in candidates]
    near_dup: Literal["done", "skipped"] = "skipped"
    if embedder is not None and catalogue.entries and candidates:
        near_dup = "done"
        texts = [f"{candidate.title}\n{candidate.summary}" for candidate in candidates]
        texts.extend(f"{entry.name}\n{entry.mechanism}" for entry in catalogue.entries)
        embedded = await embedder.embed(texts, input_type="document")
        expected = len(texts)
        if len(embedded.vectors) != expected:
            raise ValueError("embedder returned an unexpected vector count")
        catalogue_vectors = embedded.vectors[len(candidates) :]
        for index in range(len(candidates)):
            if exact_matches[index] is not None:
                continue
            scored = [
                (_cosine(embedded.vectors[index], vector), entry.id)
                for entry, vector in zip(catalogue.entries, catalogue_vectors, strict=True)
            ]
            scored.sort(key=lambda item: (-item[0], item[1]))
            if scored and scored[0][0] >= threshold:
                nearest[index] = (True, tuple(entry_id for _, entry_id in scored[:3]))

    findings: list[Finding] = []
    for finding_id, candidate, keys, duplicate_of, (near_duplicate, nearest_ids) in zip(
        ids, candidates, candidate_keys, exact_matches, nearest, strict=True
    ):
        findings.append(
            Finding(
                finding_id=finding_id,
                scope=scope,
                dry_run=dry_run,
                candidate=candidate,
                outcome="duplicate" if duplicate_of is not None else "new",
                near_duplicate=near_duplicate,
                nearest_ids=nearest_ids,
                duplicate_of=duplicate_of,
                keys=tuple(sorted(keys)),
            )
        )
    return DedupResult(findings=tuple(findings), near_dup=near_dup)
