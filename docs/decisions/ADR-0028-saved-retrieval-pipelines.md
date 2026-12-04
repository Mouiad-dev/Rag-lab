# ADR-0028: Saved retrieval pipelines

Date: 2026-12-04
Status: accepted

## Context
P9.3 lets a user compose a retrieval pipeline (retriever, up to two selectors, optional reranker) and reuse it. The owner decided on 2026-12-04 that pipelines are saved on the server, tenant/project scoped, as versioned JSON, and accepted D1 and D5. The public contract is `RetrievalPipelineSpec` v1 (`packages/contracts`, JSON Schema `retrieval-pipeline.v1.json`). Affected components: contracts, domain, storage (SQL), API, web.

## Decision
- **D1** A saved pipeline is a named, project-scoped record (`tenant_id`, `project_id` from auth) with immutable revisions. An update creates revision n+1 and needs `expected_revision`; a mismatch returns 409 `revision_conflict`.
- **D2** The spec is stored as canonical JSON plus `spec_schema_version` and `spec_sha256`. The domain treats it as opaque validated JSON (the domain does not depend on contracts). Structure is checked at save; semantic validation (index ready, embedding key, reranker available) runs at validate/preview time because the environment changes.
- **D3** The `index_version_id` must exist in the same scope at save time; otherwise the response is the same 404 as for an unknown ID.
- **D4** Names are 1-100 chars after NFC and unique among non-deleted pipelines of a project (409 `name_taken`). Description is at most 500 chars.
- **D5** Delete is soft (`deleted_at`). Deleted pipelines return 404 everywhere and free their name. Revisions are never edited.
- **D6** `created_by` is the auth actor ID. No sharing across projects. Migration `0018_saved_pipelines`.

## Alternatives
- Browser-only storage: no tenant scope, not shareable across devices, no audit.
- Mutable single row: loses the pin that runs and previews can cite.
- Hard delete: breaks references from past runs.

## Consequences
One migration (`0018_saved_pipelines`); rollback is a downgrade that drops the tables. Canonical JSON is capped at 16,384 UTF-8 bytes (`pipeline_too_large`). Scope is rechecked on every read and write. Technique and index rules live in the validator (P9.3-02b), not in the contract.

## Evidence
Contract tests in `tests/contracts/test_pipelines.py` (fixtures, committed schema, size limit, canonical stability). No table or API exists yet; those arrive in P9.3-06b to 06d.
