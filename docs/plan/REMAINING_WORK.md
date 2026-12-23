# Remaining work (after the 2026-12-08 audit)

Status: list made 2026-12-08 after a read-only audit of all 10 phases and the P10.7 fixes (commit a68f8e8). Progress is tracked in [PROGRESS.md](../PROGRESS.md). "Owner" means only the maintainer can do it (accounts, money, legal, human judgement).

## 1. Owner actions (blocking the v0.1.0 release)

| # | Item | Why | Source |
|---|---|---|---|
| O1 | Merge PR #3 and make the CI jobs `security-tests`, `security-tests-windows`, `secret-scan` and `dependency-audit` required checks | Security tests must gate the build | [LAUNCH_CHECKLIST.md](../release/LAUNCH_CHECKLIST.md) |
| O2 | Revoke or rotate the old Anthropic key (finding F4) | A key was shared in chat during P2.3 | [security_pass.md](../evidence/P10.1/security_pass.md) |
| O3 | Legal and license review (contribution grant wording, 3 LGPL psycopg packages) and a security contact | Needed before publishing | LAUNCH_CHECKLIST |
| O4 | Run the paid live tests in your own shell: P2.5 contract suite on Anthropic, R49 Anthropic prefix cache | P2.5 stays `in_progress` until then | PROGRESS P2.5, P7.4 |
| O5 | Hand-label the P6.5 judge calibration subset | Judge agreement cannot be reported with 0 labels | PROGRESS P6.5 |
| O6 | Native-speaker review of Arabic fixtures and Arabic UI strings | All Arabic text is a draft | PROGRESS P1.5, P9 |
| O7 | Real-model quickstart (`--pull-models`) on a clean machine | "New user reaches a cited answer" is only proven with a stub | PROGRESS P10.2 |
| O8 | Run the release workflow on a pre-release tag, then tag v0.1.0 | Reproducible build is unproven; nothing is tagged | PROGRESS P10.4, P10.5 |

## 2. Code gaps (can be done by agents, offline)

| # | Item | Size | Notes |
|---|---|---|---|
| C1 | C11 layout chunker | M | Was blocked on missing geometry; P9.2b now gives PDF regions. Needs layout blocks and a reading-order ADR. |
| C2 | P5.5 retrieval inspection HTTP route | S | Library `inspection.py` exists; no API route. |
| C3 | Use the per-run sandbox in a real job | M | P10.7 wired the sandbox into the worker (opt-in), but no product job sets `needs_sandbox`. Pick the first job that runs untrusted code or tools. |
| C4 | Cache revocation gate | M | Caches use `AllowAllSourceGate`; wire product source deletion to the gate. |
| C5 | OpenAI-compatible opt-in live test file | S | No `tests/live` file exists for it. |
| C6 | Load third-party plugins at API/worker startup | S | Entry-point discovery exists but is not called at startup. |
| C7 | R12 self-query `created_to` wording | XS | Prompt says exclusive, code treats it as inclusive. Align prompt or code. |
| C8 | Web UI: use `project_ids` from `/auth/me` instead of the build-time `VITE_PROJECT_ID` | S | Today the UI works with one project only. |
| C9 | Scout UI string still says reviewer is the local dev user "until authentication (P10.1)" | XS | Stale after P10.1b. |
| C10 | Dev auth mode on a non-loopback host only logs a warning | S | Consider refusing unless `environment=dev` is explicit and host is loopback. |
| C11 | `anthropic.py` docstring about structured output is out of date | XS | Docs only. |

## 3. Unverified runs (need Docker, models or a running stack)

- Docker sandbox through the worker (`RAG_FOUNDRY_SANDBOX_BACKEND=docker`).
- `-m db` suite after P10.7 (last full run 2026-12-08 before P10.7: 195 passed, 3 skipped).
- Manual run of the web UI against API + worker + Ollama (P9.2b, P9.3 R19 preview, P9.4 streaming).
- Live Temporal server: schedule update and described-args decode.
- Arabic PDF geometry; OIDC against a real identity provider; Ollama compose profile.

## 4. In progress now (owner request 2026-12-08)

- Long narrated course video (Kokoro voice, Motion Canvas): whole app A to Z, then each phase, algorithms and code.
- Detailed build guide in Markdown (`docs/guide/`).
- UI/UX revamp for technical and non-technical users with a visible pipeline flow and a "what is used here" side drawer.
