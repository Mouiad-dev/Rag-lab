# Contract compatibility matrix

Rules (REUSE_AND_INTEGRATION section 6): additive optional fields stay within v1; breaking
meaning or required-field changes need v2 and migration guidance.

## Published contracts

All schemas live in `packages/contracts/schemas/`. None declares a `$id`; the version is the
`.vN.json` file-name suffix. Current set, all version 1:

- `anchor-resolve-request.v1.json`, `anchor-resolve-response.v1.json`
- `retrieval-pipeline.v1.json`
- `run-event.v1.json`, `run-request.v1.json`, `run-response.v1.json`
- `source-anchor.v1.json`
- `source-bundle-block.v1.json`, `source-bundle-document.v1.json`, `source-bundle-manifest.v1.json`

Guard: `tests/repo/test_contract_gates.py` checks the version suffix, a SHA-256 snapshot of each
schema (`tests/repo/contract_snapshots.json`), snapshot completeness, and that every API path in
`apps/api/openapi.json` is under `/api/v1/` or is `/health`.

## Acceptance gates (REUSE_AND_INTEGRATION section 7)

| Gate | Covering test(s) | Status |
| --- | --- | --- |
| 1. Start/test with no book2video checkout, config or service | `tests/repo/test_independence.py` (manifests, path sources, imports). Checks sources and manifests only, not a start-up without the consumer. | partial |
| 2. Consumer fixture against HTTP adapter and local bundle provider | not covered | not covered |
| 3. HTTP SDK built/installed in a clean environment | not covered | not covered |
| 4. Export, validate, import a bundle, disconnect, resolve spans locally | `tests/ingestion/test_source_bundle.py::test_round_trip_resolves_every_anchor_in_another_scope_without_the_original_store`; `tests/contracts/test_bundle_contract.py` (manifest rules) | covered at library level, no HTTP service involved |
| 5. Rechunk/reindex and prove source links still resolve | not covered | not covered |
| 6. Inaccessible/deleted source, incompatible contract, interrupted export, duplicate retry, malformed bundle | not covered as a combined scenario. Related unit tests only: tampered/malformed bundles and atomic write in `tests/ingestion/test_source_bundle.py`; major-version rejection in `tests/contracts/test_bundle_contract.py`. | not covered |

## Updating a snapshot after an additive change

1. Confirm the change is additive and optional (no removed or newly required fields, no changed
   meaning). Otherwise create a `*.v2.json` schema and migration guidance instead.
2. Recompute the hash with `canonical_hash` from `tests/repo/test_contract_gates.py`
   (`json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, then SHA-256, stored with a `sha256:` prefix).
3. Update that file's entry in `tests/repo/contract_snapshots.json` and note the change in the
   changelog.
