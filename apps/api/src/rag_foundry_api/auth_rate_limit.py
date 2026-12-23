"""Failed-authentication rate limiting (ADR-0030 D8, RD4).

Only presented-but-invalid credentials are counted (``auth_invalid``). Keys are the client IP and the token public
prefix; each kind is a bounded LRU of sliding windows, so memory is capped at ``max_keys`` per kind.

Known limits:
- Counters are per process, so with N workers the effective limit is N times higher.
- Behind a proxy all clients share one IP unless uvicorn ``--proxy-headers`` and a trusted ``--forwarded-allow-ips``
  are set. ``X-Forwarded-For`` is never read here.
- The per-prefix lockout lets anyone who knows a ``public_id`` lock that token out for ``block_s`` seconds. This is
  an accepted trade-off and stays an open item.
- Parallel requests in one burst can exceed the limit, because check and record_failure are separate steps around
  the authenticator await.
- A full table evicts its oldest key, so a blocked key is dropped once about ``max_keys`` other keys of the same
  kind (10,000 IPs, or 10,000 prefixes) have failed after it.

Keys are never logged.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable


class _Entry:
    __slots__ = ("blocked_until", "failures")

    def __init__(self, limit: int) -> None:
        self.failures: deque[float] = deque(maxlen=limit)
        self.blocked_until = 0.0


class FailedAuthLimiter:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        ip_limit: int = 10,
        prefix_limit: int = 5,
        window_s: float = 60,
        block_s: float = 60,
        max_keys: int = 10_000,
    ) -> None:
        self._clock = clock
        self._limits = {"ip": ip_limit, "prefix": prefix_limit}
        self._window_s = window_s
        self._block_s = block_s
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._tables: dict[str, OrderedDict[str, _Entry]] = {"ip": OrderedDict(), "prefix": OrderedDict()}

    def key_count(self) -> int:
        with self._lock:
            return sum(len(t) for t in self._tables.values())

    def reset(self) -> None:
        with self._lock:
            for table in self._tables.values():
                table.clear()

    def check(self, ip: str, prefix: str | None) -> int | None:
        """Return whole seconds to wait when blocked, else None."""
        now = self._clock()
        remaining = 0.0
        with self._lock:
            for kind, key in (("ip", ip), ("prefix", prefix)):
                if key is None:
                    continue
                entry = self._tables[kind].get(key)
                if entry is not None and entry.blocked_until > now:
                    remaining = max(remaining, entry.blocked_until - now)
        if remaining <= 0:
            return None
        # Float rounding can put (now + block_s) - now just above block_s; never report more than the block.
        return max(1, math.ceil(min(remaining, self._block_s)))

    def record_failure(self, ip: str, prefix: str | None) -> None:
        now = self._clock()
        with self._lock:
            for kind, key in (("ip", ip), ("prefix", prefix)):
                if key is not None:
                    self._record(kind, key, now)

    def _record(self, kind: str, key: str, now: float) -> None:
        table = self._tables[kind]
        limit = self._limits[kind]
        entry = table.get(key)
        if entry is None:
            entry = table[key] = _Entry(limit)
        table.move_to_end(key)
        if entry.blocked_until > now:
            return
        while entry.failures and entry.failures[0] <= now - self._window_s:
            entry.failures.popleft()
        entry.failures.append(now)
        if len(entry.failures) >= limit:
            entry.blocked_until = now + self._block_s
            entry.failures.clear()
        while len(table) > self._max_keys:
            table.popitem(last=False)
