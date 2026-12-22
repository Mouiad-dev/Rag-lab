# ADR-0037: User controls, overrides, admin lock and monthly cap

Date: 2026-12-15
Status: accepted (owner, 2026-12-16)

## Context

The v1.2 brief (section 6) asks for 17 plain controls on a Controls page. Each maps to an existing config field, is stored per project, can have a per-user value, and can be locked by an admin. The server must validate every value with strict ranges. Brief section 4 asks for a monthly cap; ADR-0036 D7 added the `MonthlyCapSource` port with `NoMonthlyCap` until this step. Privacy switches and paid models default to off. A chunking change needs re-indexing, and it starts only after the user confirms.

| Roadmap step | Scope |
| --- | --- |
| P11.5 | 17 per-project controls, per-user values, admin lock, strict validation, experiment-config mapping, stored and enforced monthly cap, "Next question: up to $X", re-index confirmation, Controls page |

## Decision

- **D1 One registry.** The 17 controls live in one registry in `rag_foundry_domain.controls`. Each control has: id, group, kind (`switch`, `choice` or `money`), default, choices, `project_only`, `applies` (`ask`, `tests_only` or `next_index`) and the experiment-config path it maps to. The web shows labels; ids never change.
- **D2 Two kinds of default.** Policy controls always have a value: paid models off, both money caps "0", the 3 privacy switches off, "Always show sources" on, "Allow I don't know" on, search by `meaning`, check again off, look again `0`, reuse answers off. Tuning controls (how creative, how many sources to read, max wait, piece size, overlap) are `unset` until someone sets them. Unset means today's runtime setting or request value, unchanged.
- **D3 Storage.** Migration `0026_controls` adds `project_controls` (one row per tenant, project and control: value, locked, version, updated_by, updated_at) and `user_controls` (the same, per actor). We do not reuse the append-only `runtime_setting_overrides` table: it has no user level, no lock, and its keys are fixed by a CHECK list.
- **D4 Precedence.** Locked project value, then user value, then project value, then default. A lock hides user values; they are kept, not deleted. A user money value can only be lower than the project value (or the default).
- **D5 Who can change what.** Admins set project values and locks. Members set only their own values. `project_only` controls (month cap, keep text in logs, piece size, overlap) have no user values. A member write to a locked control returns 403 `control_locked`.
- **D6 Strict server validation.** Switch: a JSON bool. Choice: one listed id. Money: a decimal string with at most 6 decimals; per question 0 to 10 USD, per month 0 to 1000 USD. Overlap must be at most piece size / 4 (the C05 rule), else `overlap_too_large`. Piece size and overlap count characters (C05 counts code points), not words or tokens.
- **D7 What Ask uses today.** Ask honours: paid switch, both caps, "send file text", how creative, sources to read, max wait. These are `tests_only` (stored and mapped to experiment config, not used by Ask yet): web fallback, keep text in logs, always show sources, "I don't know", search by, check again, look again, reuse answers. The page shows a hint for each. Ask keeps dense R02; Words (R03) and Both (R06 with R07) need a lexical abstention gate first.
- **D8 Runner gates.** Before any model call, in this order: `paid_calls_off`, `file_text_not_allowed`, `cost_unbounded`, `question_cap_reached`, `monthly_cap_reached`, then `non_local_model` as today. How creative sets `answer.temperature`. Max wait sets `run.deadline_s = min(control, runtime)`. Both enter `settings_sha256` with source `control:project` or `control:user`. The `RunBudget` limit is min(question cap, month cap minus spent) when any step is paid, else 0.
- **D9 Monthly cap.** `ControlsMonthlyCap` implements `MonthlyCapSource` from the project value. The default "0" means no paid spending. The cap is project-wide.
- **D10 Next question estimate.** `GET .../controls/estimate` uses the worst-case question (`MAX_QUESTION_CHARS` code points of 4 bytes each) and the caller's effective controls. It reports `data_location` (`this_computer` or `online`) from the runner's real profiles.
- **D11 Re-index.** Changing piece size or overlap only saves the value. The web asks the user to confirm, then calls `POST .../index-versions/{id}:rebuild`, which enqueues job `index.build` (local embedding only) with the chunk values pinned in the payload. The old index version is kept.
  - **Amendment 2026-12-22 (P11.9-02).** `POST .../index-versions` (admin) enqueues the same job for the newest view of every document's latest version, at most 100 views. The payload names the views (`extraction_view_ids`) instead of an old index version; exactly one of the two is set, so old payloads stay valid. A repeated request returns the same job, unless that job failed, was cancelled, or its index is no longer the newest one. The worker loads every view through the job's scope.
  - Migration 0028 adds the nullable column `index_versions.planned_chunk_count`: the number of chunks prepared before embedding starts. Old rows stay null (unknown). `GET .../pipeline-status` (any project member) reports it next to the chunks saved so far. A build is not reported as running when a newer index is ready, when the index job behind it has ended, or when it started more than 30 minutes ago. 30 minutes is the time limit of the job. `rag-foundry-index build` has no job and no limit, so a longer command-line build is no longer reported although it still runs. Index versions do not record which job made them, so any index job of the project that ends while a separate command-line build runs also hides that build from the status.

## Consequences

- Every P11.5 spec cites one source for control ids, defaults, precedence, permissions and validation.
- The monthly cap from ADR-0036 D7 becomes real: with the default "0", paid steps stop with a plain message.
- Some controls are stored but do not change Ask yet (D7). The page must say so for each one, so no control looks like it works when it does not.
- Two new tables need tenant-scope tests and migration up/down tests.

## Open items

- Money ranges (10 USD per question, 1000 USD per month) are a first guess.
- The brief says "words" for piece size; we use characters.
- Under the C05 rule, Small (200) allows only overlap 0, and Normal (400) does not allow 120.
- Wiring R03, R06, R19, retrieval rounds, cache and web fallback into Ask.
- An audit history of control changes.
- Per-user monthly caps.
