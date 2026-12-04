"""Deterministic fetcher for tests and local development."""

from datetime import datetime

from rag_foundry_scout.models import Candidate
from rag_foundry_scout.ports import FetchBatch


class FakeFetcher:
    def __init__(self, items: tuple[Candidate, ...], error_codes: tuple[str, ...] = ()) -> None:
        self._items = tuple(items)
        self._error_codes = tuple(error_codes)
        self.received: list[tuple[datetime, int]] = []

    async def fetch(self, since: datetime, limit: int) -> FetchBatch:
        self.received.append((since, limit))
        return FetchBatch(items=self._items[:limit], error_codes=self._error_codes)
