"""Tick persisted UTC cron schedules and enqueue each due fire once."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from rag_foundry_worker.jobs.cron import next_after
from rag_foundry_worker.jobs.ports import JobError


class Scheduler:
    """Schedule coordinator using one injected timezone-aware UTC clock."""

    def __init__(self, store: Any, clock: Callable[[], datetime]) -> None:
        self.store = store
        self.clock = clock

    async def tick(self, now: datetime | None = None) -> int:
        """Fire due schedules, coalescing missed ticks into one job per schedule."""
        current = self.clock() if now is None else now
        if current.tzinfo is None or current.utcoffset() != timedelta(0):
            raise JobError("job_store_invalid", retryable=False)
        fire = getattr(self.store, "fire_due_schedules", None)
        if fire is None:
            return 0
        return await fire(current.astimezone(UTC), next_after)
