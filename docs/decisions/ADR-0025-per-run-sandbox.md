# ADR-0025: Per-run sandbox port and destroy-always lifecycle

Date: 2026-11-28
Status: proposed

## Context
P8.3 needs generated code and constrained SQL to run away from the API process (`PROJECT_ARCH.md` section 12). Before any execution backend exists we need one port, one workspace shape and one cleanup guarantee, so that fake, container and later stronger backends are interchangeable.

## Decision
- New package `packages/sandbox` (`rag-foundry-sandbox`, depends on domain and pydantic only).
- Port `Sandbox`: `create`, `stage`, `execute`, `collect`, `destroy`. Frozen `SandboxSpec` (wall time, memory, pids, disk, stage/output/stdio byte caps, `network: none`, declared outputs). The handle carries a random `sandbox_id`, `run_id`, `scope` and `backend_id`. Every call rechecks scope and run id (`scope_mismatch`); unknown or destroyed ids give `sandbox_gone`.
- Workspace: one directory per sandbox with `in/` and `out/`. Names are single safe components (no separators, drive letters or reserved Windows names). Only staged inputs go in; only declared outputs come out, read from an opened fd after `lstat` and `fstat` checks (no symlinks, no hardlinks on POSIX, size cap). Undeclared files are counted, never read. `O_NOFOLLOW` does not exist on Windows, so the symlink-swap TOCTOU protection is POSIX-only, like the hardlink check.
- Lifecycle: `sandbox_run(...)` destroys in `finally`, shielded from cancellation. A destroy failure never replaces the body error; it is attached as a `destroy_failed` note. Errors carry a code only, never paths or content.
- Owner decision D1 (2026-11-28): the first real backend is a Docker container driven through the `docker` CLI (P8.3-03).
- D1 details: `ContainerSandbox` runs `docker create/start -a/kill/rm/inspect/ps` with fixed argv (no shell, no SDK, minimal CLI env). Hardening: `--pull never`, `--network none`, `--read-only`, `--cap-drop ALL`, `no-new-privileges`, non-root numeric user (never uid/gid 0), memory with equal swap, pids, `--ulimit fsize`, tmpfs `/tmp` with `noexec,nosuid`, `in/` read-only, `out/` writable, no log driver. One container per execute, removed after it; destroy also removes by label and verifies none are left. Podman is out of scope for v1.
- `--env K=V` values are visible in the host process list; brokered secrets are refused by the exec policy anyway. Rootless Docker is detected once via `docker info --format '{{.SecurityOptions}}'` (only when no `user` is passed) and then uses `65534:65534`.
- D2: image is official `python:3.12-slim` pinned by `@sha256:` digest; the pull is owner-gated. The live run (`RAG_LIVE_SANDBOX=1`, `RAG_SANDBOX_IMAGE=<pinned ref>`) is separate.
- Known gaps: bind-mounted `out/` has no total disk quota during the run (per-file `fsize`; total checked at collect); Docker Desktop for Windows may not preserve symlinks in bind mounts; not a hostile multi-tenant boundary; a pids kill is not detected as `killed="pids"`.

## Alternatives
- Plain subprocess: simplest, no isolation; rejected for model-generated code.
- microsandbox/libkrun microVM, gVisor, Firecracker: stronger isolation, heavier setup, weaker Windows and dev support.
- Microsoft MXC, NVIDIA OpenShell: young or vendor-tied; revisit later.
- WebAssembly: good isolation, limits what code can run.

Stronger backends can be added behind the same port before shared production (P10.1).

## Consequences
File-level checks here are hygiene, not code isolation: `RunWorkspace` has `isolation = "none"` and cannot execute. A hardened container is a development baseline, not a hostile multi-tenant boundary. The run reaper removes owned orphan workspaces after worker loss. Jobs marked `reap_failed` stay parked until an operator acts; the engine does not automatically retry cleanup. A `destroy_failed` after a run remains a known gap because it has no recovery queue. Artifact persistence belongs to P8.4. Rollback: remove the package; nothing else depends on it yet.

## Evidence
Tests in `tests/sandbox` cover names, cross-run scope, symlinks and hardlinks, declared-only outputs, destroy without following links, and cleanup on success, error and cancel. Symlink tests skip when the OS refuses link creation. P8.3-03 adds offline argv/fake-runner tests; container and network behaviour is proven only by the owner-gated live run.
