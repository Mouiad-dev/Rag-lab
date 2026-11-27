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

## Alternatives
- Plain subprocess: simplest, no isolation; rejected for model-generated code.
- microsandbox/libkrun microVM, gVisor, Firecracker: stronger isolation, heavier setup, weaker Windows and dev support.
- Microsoft MXC, NVIDIA OpenShell: young or vendor-tied; revisit later.
- WebAssembly: good isolation, limits what code can run.

Stronger backends can be added behind the same port before shared production (P10.1).

## Consequences
File-level checks here are hygiene, not code isolation: `RunWorkspace` has `isolation = "none"` and cannot execute. A hardened container is a development baseline, not a hostile multi-tenant boundary. Job-engine wiring, orphan sweep after a worker crash and artifact persistence belong to P8.4. Rollback: remove the package; nothing else depends on it yet.

## Evidence
Tests in `tests/sandbox` cover names, cross-run scope, symlinks and hardlinks, declared-only outputs, destroy without following links, and cleanup on success, error and cancel. Symlink tests skip when the OS refuses link creation. No container or network behaviour is tested by this task.
