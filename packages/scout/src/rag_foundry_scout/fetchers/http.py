"""Allowlist-enforcing, bounded HTTP client for scout fetchers."""

import asyncio
import importlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse


class GuardedFetchError(ValueError):
    """A stable machine-readable fetch failure with no response content."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _load_httpx() -> Any:
    try:
        return importlib.import_module("httpx")
    except ImportError as exc:
        raise GuardedFetchError("httpx_unavailable") from exc


class GuardedClient:
    """Fetch HTTPS URLs from exact allowlisted hosts, with limits and no redirects.

    An instance belongs to one event loop (its per-host locks are per-loop).
    """

    def __init__(
        self,
        allowed_hosts: tuple[str, ...] | list[str] | set[str],
        min_interval_s: float,
        max_bytes: int = 2_000_000,
        timeout_s: float = 20,
        transport: Any = None,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.allowed_hosts = frozenset(allowed_hosts)
        self.min_interval_s = max(0.0, float(min_interval_s))
        self.max_bytes = max_bytes
        self.timeout_s = timeout_s
        self.transport = transport
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleep = sleep
        self._last_request: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def __repr__(self) -> str:
        return (
            f"GuardedClient(allowed_hosts={self.allowed_hosts!r}, min_interval_s={self.min_interval_s!r}, "
            f"max_bytes={self.max_bytes!r}, timeout_s={self.timeout_s!r})"
        )

    def now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise GuardedFetchError("clock_invalid")
        return value.astimezone(UTC)

    async def get(
        self, url: str, *, headers: dict[str, str] | None = None, params: dict[str, Any] | None = None
    ) -> bytes:
        parsed = urlparse(url)
        host = parsed.hostname
        if parsed.scheme != "https" or not host:
            raise GuardedFetchError("https_required")
        if host not in self.allowed_hosts:
            raise GuardedFetchError("host_not_allowed")
        if self.max_bytes < 0:
            raise GuardedFetchError("response_too_large")

        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            now = self.now().timestamp()
            previous = self._last_request.get(host)
            if previous is not None:
                remaining = self.min_interval_s - (now - previous)
                if remaining > 0:
                    await self._sleep(remaining)
            self._last_request[host] = self.now().timestamp()
            try:
                return await self._fetch(url, headers, params)
            finally:
                self._last_request[host] = self.now().timestamp()

    async def _fetch(self, url: str, headers: dict[str, str] | None, params: dict[str, Any] | None) -> bytes:
        httpx = _load_httpx()
        request_headers = dict(headers or {})
        request_headers["User-Agent"] = "rag-foundry-scout"
        try:
            async with httpx.AsyncClient(
                transport=self.transport,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(self.timeout_s),
            ) as client:
                async with client.stream("GET", url, params=params, headers=request_headers) as response:
                    if 300 <= response.status_code < 400:
                        raise GuardedFetchError("redirect_refused")
                    if not 200 <= response.status_code < 300:
                        raise GuardedFetchError("http_error")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > self.max_bytes:
                            raise GuardedFetchError("response_too_large")
                        body.extend(chunk)
                    return bytes(body)
        except GuardedFetchError:
            raise
        except (httpx.TimeoutException, httpx.ConnectTimeout):
            raise GuardedFetchError("request_timeout") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise GuardedFetchError("request_failed") from None
