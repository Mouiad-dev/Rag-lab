"""Handler registry with enqueue-time and claim-time payload validation."""

import asyncio
import hashlib
import json
import math
from typing import Any

from pydantic import BaseModel, ValidationError

from rag_foundry_jobs.ports import JobContext, JobError, JobHandler

_SECRET_PARTS = ("key", "token", "secret", "password", "auth", "cookie", "bearer", "dsn")


def payload_hash(payload: dict) -> str:
    encoded = json.dumps(payload, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _reject_secret_keys(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).casefold()
            if any(part in normalized for part in _SECRET_PARTS):
                raise JobError("payload_secret_key", retryable=False)
            _reject_secret_keys(child)
    elif isinstance(value, list):
        for child in value:
            _reject_secret_keys(child)


def validate_job_payload(payload_model: type[BaseModel], payload: dict) -> None:
    """Apply the shared payload safety and model checks for a job contract."""
    _reject_secret_keys(payload)
    try:
        payload_model.model_validate(payload)
    except ValidationError:
        raise JobError("job_payload_invalid", retryable=False) from None


def handler_timeout_s(handler: object) -> float | None:
    """Optional per-handler timeout in seconds; None means no engine-side timeout."""
    return getattr(handler, "timeout_s", None)


def _valid_timeout(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return math.isfinite(value) and value > 0


async def run_handler(handler: JobHandler, ctx: JobContext, payload: Any, timeout_s: float | None) -> None:
    """Run a handler under its optional timeout; shared by every job engine.

    A handler that swallows the timeout cancellation and returns is still recorded as job_timeout.
    A handler that never returns (or never awaits) cannot be stopped in-process.
    """
    if timeout_s is None:
        await handler.run(ctx, payload)
        return
    try:
        async with asyncio.timeout(timeout_s) as cm:
            await handler.run(ctx, payload)
    except TimeoutError:
        if cm.expired():
            raise JobError("job_timeout") from None
        raise
    if cm.expired():
        raise JobError("job_timeout")


class JobRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, JobHandler] = {}

    def register(self, job_type: str, handler: JobHandler) -> None:
        if not job_type.strip() or job_type in self._handlers:
            raise ValueError("job type must be nonblank and unique")
        if not _valid_timeout(handler_timeout_s(handler)):
            raise ValueError("handler timeout_s must be None or a finite number > 0")
        if not isinstance(handler.payload_model, type) or not issubclass(handler.payload_model, BaseModel):
            raise TypeError("handler payload_model must be a Pydantic model")
        self._handlers[job_type] = handler

    def get(self, job_type: str) -> JobHandler:
        try:
            return self._handlers[job_type]
        except KeyError:
            raise JobError("job_type_unknown", retryable=False) from None

    def validate_payload(self, job_type: str, payload: dict) -> None:
        handler = self.get(job_type)
        validate_job_payload(handler.payload_model, payload)
