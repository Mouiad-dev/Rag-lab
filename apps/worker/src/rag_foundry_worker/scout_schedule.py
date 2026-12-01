"""Idempotent creation or reconciliation of the local Tech Scout schedule."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from rag_foundry_domain import Scope

from rag_foundry_worker.jobs.cron import CronInvalid, next_after
from rag_foundry_worker.jobs.ports import JobError


async def ensure_scout_schedule(engine_kind: str, store_or_engine: Any, scope: Scope, cron: str) -> dict:
    """Ensure one enabled ``scout.run`` schedule exists for this scope."""
    try:
        next_fire_at = next_after(cron, datetime.now(UTC))
    except (CronInvalid, ValueError):
        raise JobError("scout_config_invalid", retryable=False) from None

    payload = {"dry_run": False}
    if engine_kind == "temporal":
        try:
            return await store_or_engine.add_schedule(scope, job_type="scout.run", cron=cron, payload=payload)
        except JobError:
            raise
        except Exception:
            raise JobError("job_store_unavailable") from None

    if engine_kind != "postgres":
        raise JobError("job_store_unavailable", retryable=False)

    store = getattr(store_or_engine, "store", store_or_engine)
    try:
        schedules = await store.list_schedules(scope)
        existing = [row for row in schedules if row["job_type"] == "scout.run"]
        if not existing:
            return await store.create_schedule(
                scope,
                job_type="scout.run",
                cron=cron,
                payload=payload,
                next_fire_at=next_fire_at,
            )

        schedule = existing[0]
        row = schedule
        if schedule["cron"] != cron or not schedule["enabled"]:
            row = await store.update_schedule(
                scope,
                schedule["schedule_id"],
                job_type="scout.run",
                cron=cron,
                payload=payload,
                next_fire_at=next_fire_at,
                enabled=True,
            )
        for duplicate in existing[1:]:
            await store.delete_schedule(scope, duplicate["schedule_id"])
        return row
    except JobError:
        raise
    except Exception:
        raise JobError("job_store_unavailable") from None
