"""Handler registry with enqueue-time and claim-time payload validation."""

import hashlib
import json

from pydantic import BaseModel, ValidationError

from rag_foundry_worker.jobs.ports import JobError, JobHandler

_SECRET_PARTS = ("key", "token", "secret", "password", "auth", "cookie", "bearer", "dsn")


def _payload_hash(payload: dict) -> str:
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


class JobRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, JobHandler] = {}

    def register(self, job_type: str, handler: JobHandler) -> None:
        if not job_type.strip() or job_type in self._handlers:
            raise ValueError("job type must be nonblank and unique")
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
        _reject_secret_keys(payload)
        try:
            handler.payload_model.model_validate(payload)
        except ValidationError:
            raise JobError("job_payload_invalid", retryable=False) from None
