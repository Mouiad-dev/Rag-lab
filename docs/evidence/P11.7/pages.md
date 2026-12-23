# P11.7 evidence: For dev, Files and Inbox pages

Status: built on branch `v1.2/calm-ui-and-login` (not pushed). Nothing was tried by hand against a running API; web tests only (`npm.cmd test` at d570ce7: 45 files, 681 passed).

## Reachable

- For dev with 10 pill tabs, including `/dev/assistant` and Keys (09a, 10).
- Old lab routes redirect (replace, search kept) to `/dev/*` (09b).
- `/files` Calm page (upload card, table, side sheet with versions) and `/dev/files` step page with the upload inspector for flow steps 1-4 (12).
- `/inbox` with Approvals (13a) and Tasks (13b) tabs. Old TasksPage and `/tasks-legacy` removed.

## Files

- Overview route (11): scoped, paging max 50, unknown values are null and shown as "Not known", versionless documents skipped.
- Status is only Ready or Not read yet (`ready` / `not_read`). Polling while reading.
- N+1 queries in the overview (max 50 per page): open item.

## Inbox

- Approvals: confirm dialog shows args as text; sends `args_sha256` (hash binding); self-requests blocked unless the policy allows; admin policy card moved here.
- Tasks: task cards, Cancel with confirm, paging and polling kept; "Started by: not recorded" because jobs store no requester.
- Policy query waits for `/me`. `useApprovals` is not gated on `/me` (one wasted call).

## Design decisions without mockups

- Files and Inbox pages designed here (no mockups); pill tabs instead of the side list in mockup 08; no Base URL field.

## Open items

- Arabic strings for Keys, Files and Inbox are drafts for native-speaker review.
- Files status has only Ready / Not read yet.
