# P11.8 evidence: end-to-end tests, accessibility, design fixes and release docs

Status: built on branch `v1.2/calm-ui-and-login` (not pushed). Date: 2026-12-22. Browser: installed Google Chrome on Windows.

## Browser tests

- `npm run e2e` (stubbed API): 84 passed. It holds 24 page and flow tests and 60 accessibility scans.
- `npm run e2e:full` (local in-memory API, fake models): 2 passed. English journey: sign in, ask, live flow, source, cost, sign out. Arabic: ask, right-to-left layout, citation and source highlight.

## Accessibility scan

- `@axe-core/playwright` 4.14.1, rules `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`, no rule disabled.
- 12 routes in 5 variants: English, Arabic and English dark at 1280x720; English and Arabic at 390x844. `/dev` redirects to `/dev/keys`, so those two scan the same page.
- Each scan first checks the final path, loaded content, no loading state, no alert, no request without a stub, and no sideways page scroll.
- First scan: 24 of 26 failed. Found and fixed over P11.8:
  - the account button's label did not match its visible text (all signed-in pages);
  - the "Next question" pill on Controls was unreadable in the dark theme (contrast 1.17);
  - the Cost table could not be scrolled with a keyboard on a phone. The Accuracy review table and both How it works lines had the same gap and were fixed with it.
- Three more failures were scan timing (a button measured during its 150 ms fade-in). The scan now waits for the settled page.
- With the old Controls colour or the old Files layout put back, the matching scan fails.

## Design check

A visual check of all 12 routes (1440x900 and 390x844, English and Arabic, light and dark) with fuller sample data found 21 defects. All were fixed and checked again: 19 were confirmed at the first recheck and the other 2, plus 5 smaller findings, at the second. The larger ones:

- Controls: long rows collapsed to one word per line.
- Users and Files: the whole page scrolled sideways on a phone.
- Files: the file picker was unstyled and could not be translated.
- Top bar: wrapped badly on tablets and hid the current page on phones.
- Arabic: names, file names and the `$` sign were on the wrong side.
- Dark theme: native checkboxes, radios and date fields stayed light.
- Cost: no page title or Try again button when loading failed.

## Docker sign-in setting

`compose.yaml` did not pass `RAG_FOUNDRY_JWT_SECRET` or the key-store settings to the containers, so password sign-in could not work there. They are now passed. Checked with `docker compose config` only: unset stays unset, a set value reaches the API. A real sign-in on the Docker stack was not run.

## Other checks

- `uv run python scripts/tasks.py check`: exit 0, 5520 passed, 227 skipped.
  An earlier run while browsers were loading the machine had 1 failure: the 5 s limit in `test_pathological_inputs_finish_quickly` took 8.9 s; it passes alone and in the clean rerun.
- Web `npm test`: 690 passed; `typecheck`, `lint`, `format:check` exit 0.
- `apps/api/openapi.json` and `apps/web/src/api/schema.d.ts` were already current: regenerating both gave no diff.
- `uv run python scripts/security_checks.py secrets`: 37 new hits were read one by one and added to `.secrets.baseline`. All are field names, UI labels, timestamps, one hash of an empty config, or made-up test values. Rerun: 112 findings, 112 baselined, 0 new.

## First CI run (PR 6, run 51063744620, 2026-12-22)

- Passed: `web-e2e` (first run, Playwright Chromium on Linux), `web`, `check (ubuntu-latest)`, `security-tests-windows`, `dependency-audit`, three CodeQL analyses.
- `db-tests`: 229 passed, 2 failed, 6 skipped. All migrations up to 0027 ran on Postgres for the first time. Both failures were in the tests: they built the cipher with the wrong arguments. `security-tests` failed on the same tests.
- `check (windows-latest)`: 1 failed, 5431 passed. The worker health check called a file stale when its time was a few ms ahead of the clock. It now allows 1 s.
- `secret-scan`: 1 new hit, a CSS class name in a P11.2 spec. The scan on Windows had silently skipped files it could not decode; it now runs in UTF-8 mode and gives the same 113 findings as Linux.
- CodeQL: an error message in the test server printed the name (not the value) of the password variable. The message no longer uses it.
- Local after the fixes: `pytest tests/worker/test_main.py tests/security/test_security_checks.py tests/e2e_server` 50 passed; secret scan 0 new. The two database tests need Postgres, so only the next CI run can prove them.

## Not run

- Live Ollama or paid provider runs of the new features.
- Manual screen-reader and keyboard-only audits. Dialogs and open menus are not in the axe scan.
- Native-speaker review of the new Arabic text.

## Open items

- `/dev` tables in Retrieval, Pipelines and Settings scroll without keyboard focus on narrow screens; only `/dev/keys` is scanned.
- Test sets need your own compose override (`RAG_FOUNDRY_TEST_SETS_DIR` and a mount).
- `scripts/quickstart.py` treats exit code 2 of `bootstrap` as "an admin token already exists", which the CLI no longer checks.
