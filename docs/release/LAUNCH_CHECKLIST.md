# v0.1.0 launch checklist

Owner runs these items. Nothing here is done by the coder. Record the evidence in the place named on each item, then update [PROGRESS](../PROGRESS.md) at the end. Do not paste secret values, tokens or credential text into any record.

## License and legal

- [x] Fill the owner name in the Required Notice in `LICENSE` (done in commit 336a7af).
  - Command: `git show 336a7af -- LICENSE`
  - Evidence: that commit.
- [ ] Get legal answers on the CONTRIBUTING relicensing grant versus a CLA, and on whether PolyForm Strict fits the plan to relicense later.
  - Command: none (legal review). Read [CONTRIBUTING](../../CONTRIBUTING.md) with counsel.
  - Evidence: written answer filed with the owner; link it in PROGRESS.
- [ ] Note that copies taken while the repository was MIT keep MIT rights for that old code.
  - Command: none (legal review).
  - Evidence: the counsel answer from the item above.
- [ ] Review the copyleft dependencies flagged by the license report, including psycopg (LGPL-3.0).
  - Command: `uv run python scripts/license_report.py`
  - Evidence: the report output and the owner's decision for each flagged dependency.

## Pull request, CI and branch protection

- [ ] Get CI green on PR Mouiad-dev/Rag-lab#3 (PR #2 was merged green on 2026-12-06) with all jobs included (`quickstart-smoke`, the secret scan job, `dependency-audit`, `security-tests` and `security-tests-windows`), then merge it.
  - Command: `gh pr checks 3 --repo Mouiad-dev/Rag-lab`
  - Evidence: the green run URL for each job, recorded in PROGRESS.
- [ ] Set those jobs as required status checks in branch protection for `main`.
  - Command: `gh api repos/Mouiad-dev/Rag-lab/branches/main/protection --jq .required_status_checks`
  - Evidence: the command output after the change shows the five jobs.
- [ ] Approve the wording change to `CLAUDE.md` and `.claude/rules`.
  - Command: `git diff main -- CLAUDE.md .claude/rules`
  - Evidence: the owner's approval recorded in the PR.

## Contacts and credentials

- [ ] Set the SECURITY and Code of Conduct contact address.
  - Command: `git diff -- SECURITY.md CODE_OF_CONDUCT.md`
  - Evidence: the merged diff.
- [ ] Rotate the old Anthropic credential (finding F4 in the security pass).
  - Command: none (provider console action by the owner).
  - Evidence: the date of the rotation in PROGRESS. Do not record the credential value.

## Real-model and live checks

- [ ] Run the real-model quickstart on a clean machine. It downloads several GB.
  - Command: `python scripts/quickstart.py --pull-models`
  - Evidence: the machine description, the date, the exit code and the model names, recorded in PROGRESS.
- [x] Run the live sandbox test (`RAG_LIVE_SANDBOX`). Done 2026-12-08: 4 passed, 1 skipped (see PROGRESS History 2026-12-07).
  - Command: `RAG_LIVE_SANDBOX=1 uv run pytest tests/live/test_sandbox_container_live.py -v -s`
  - Evidence: the pytest summary line, recorded in [security_pass.md](../evidence/P10.1/security_pass.md) or PROGRESS.
- [ ] Get a native-speaker review of the Arabic UI strings.
  - Command: none (human review).
  - Evidence: the reviewer's role, the date and the list of strings changed.

## Tags, images and the release

- [ ] Run the release workflow as a dry run first (it builds twice and compares, and never pushes).
  - Command: `gh workflow run release.yml --repo Mouiad-dev/Rag-lab --ref main`, then `gh run list --workflow release.yml --limit 3`
  - Evidence: the run URL and both build digests from the log, recorded in PROGRESS. They must be equal.
- [ ] Tag `v0.1.0-rc.1` on the merged main commit and push it.
  - Command: `uv run python scripts/release.py check`, then `git tag -a v0.1.0-rc.1 -m "v0.1.0-rc.1"` and `git push origin v0.1.0-rc.1`
  - Evidence: the tag commit SHA in PROGRESS.
- [ ] Check that the release workflow's two digests match.
  - Command: `gh run list --workflow release.yml --limit 3`, then open the run log and compare the two digests.
  - Evidence: both digests, copied into PROGRESS. They must be equal.
- [ ] Tag `v0.1.0`.
  - Command: `git tag -a v0.1.0 -m "v0.1.0"` and `git push origin v0.1.0`
  - Evidence: the tag commit SHA in PROGRESS.
- [ ] Make the GHCR package public. This is distribution by the licensor. The image carries `LICENSE` and the license label, and use still requires the owner's permission.
  - Command: change the package visibility in the GitHub package settings.
  - Evidence: the visibility setting and the date, recorded in PROGRESS.
- [ ] Publish the GitHub release from the notes draft. The license must be stated in the text.
  - Command: `gh release create v0.1.0 --title "RAG Foundry v0.1.0" --notes-file docs/release/v0.1.0-notes.md`
  - Evidence: the release URL, and a check that the text states the PolyForm Strict License 1.0.0 near the top.

## Close

- [ ] Update [PROGRESS](../PROGRESS.md) with each command and its result.
  - Command: none.
  - Evidence: the PROGRESS entry for P10.5.
