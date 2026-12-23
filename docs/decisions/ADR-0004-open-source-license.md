# ADR-0004: Repository license

Date: 2026-12-23 (first decided 2026-12-06)
Status: accepted (MIT)
Decided by: owner

## Decision
The whole repository is open source under the MIT License, copyright (c) 2026 Mouiad Ali. This replaces the interim PolyForm Strict License 1.0.0, which is not an OSI-approved open-source license.

- `LICENSE` is the MIT text from the initial commit (dcaec81) with the owner name Mouiad Ali. Every workspace member carries the same file.
- Python package metadata uses `license = "MIT"` with `license-files = ["LICENSE"]` (PEP 639). `apps/web/package.json` and the image label also say `MIT`.
- `scripts/license_report.py` lists dependency licenses and flags copyleft, unknown or missing ones for owner review. It is a report, not a gate.
- Dependencies keep their own licenses. The report flags three LGPL-3.0 packages (psycopg, psycopg-binary, psycopg-pool).
- Task specs in `docs/tasks/` and dated history entries still name PolyForm Strict, because they record what was true then.

## History: interim decision (2026-12-06, superseded)
The repository is source-available under the PolyForm Strict License 1.0.0. This replaces the earlier open-source plan (MIT, with Apache-2.0 recommended; see the history below). Use of the software requires the owner's permission beyond what the license grants, and changes enter the repository only through pull requests (see `CONTRIBUTING.md`).

This is an interim choice. The owner expects to relicense later, so `CONTRIBUTING.md` asks contributors for a grant that keeps relicensing possible.

- License text: <https://polyformproject.org/licenses/strict/1.0.0>, fetched from `https://raw.githubusercontent.com/polyformproject/polyform-licenses/1.0.0/PolyForm-Strict-1.0.0.md` on 2026-12-06.
- SHA-256 of the fetched text (the `LICENSE` file without its first two lines, the Required Notice and a blank line): `9eb48619fbc193ab7bb327b090cfcc703000265b83e670f81f231d0b1c43c56e`.
- `LICENSE` line 1 is `Required Notice: Copyright 2026 Mouiad Ali` (owner name confirmed 2026-12-06).
- SPDX has no identifier for PolyForm Strict (it lists only PolyForm-Noncommercial-1.0.0 and PolyForm-Small-Business-1.0.0). Python package metadata therefore uses `license = "LicenseRef-PolyForm-Strict-1.0.0"` with `license-files = ["LICENSE"]` (PEP 639). `apps/web/package.json` uses the npm-documented `"SEE LICENSE IN LICENSE"`.
- `scripts/license_report.py` lists dependency licenses and flags copyleft, unknown or missing ones for owner review. It is a report, not a gate.

## History: original proposal (2026-10-26, superseded)

### Context
The goal is a public repository that anyone can use and extend with plugins. The initial commit already contains a `LICENSE` file with the MIT License. No outside contributions have been accepted yet, so the license can still change without asking contributors. The project depends mostly on permissively licensed libraries; each dependency must still be checked when added.

### Options
| | MIT | Apache-2.0 |
|---|---|---|
| Length and simplicity | Very short, widely understood | Longer |
| Explicit patent grant | No | Yes, with patent-retaliation clause |
| Contribution terms | Implicit | Section 5: contributions are under the same license by default |
| NOTICE / change marking | No | NOTICE file and change statements required when redistributing |
| Compatibility | GPLv2 and v3 compatible | GPLv3 compatible, not GPLv2-only |
| Common in AI infrastructure | Yes | Yes (many ML frameworks and serving tools) |

### Recommendation
**Apache-2.0.** The project invites third-party plugins and contributions in an area (retrieval, ML systems) where patents exist; the explicit patent grant and contribution clause protect users and contributors at little cost. MIT remains a valid choice if maximum simplicity matters more.

### If the open-source plan had been accepted
- Replace `LICENSE` with the Apache-2.0 text, add a short `NOTICE`, and update README and CONTRIBUTING.
- Optionally require DCO sign-off (`git commit -s`) instead of a CLA.
- If MIT is kept, mark this ADR `accepted (MIT)` and change nothing else.

## Consequences
The license choice also affects which code can be copied into the repo. Dependencies with copyleft or unknown licenses need owner review before they ship. Third-party or proprietary code is never copied without a compatible license (rule in `.claude/rules/40-security.md`).
