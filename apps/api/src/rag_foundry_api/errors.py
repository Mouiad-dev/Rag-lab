"""One error envelope for every API error. Messages are fixed text: no input echo, filenames or paths."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from rag_foundry_domain import (
    AnchorError,
    EmptyUploadError,
    IntakeError,
    InvalidFilenameError,
    InvalidTextEncodingError,
    MediaTypeMismatchError,
    NotFoundError,
    ObjectStoreError,
    UnsupportedMediaTypeError,
    UploadTooLargeError,
)
from rag_foundry_domain.errors import (
    ControlsError,
    IndexingError,
    PipelineError,
    PromptError,
    RunError,
    SettingsError,
    StoreError,
)
from rag_foundry_providers.errors import BudgetError, ProviderError
from starlette.exceptions import HTTPException

_RETRYABLE = frozenset({429, 503})

_INTAKE_STATUS: tuple[tuple[type[IntakeError], int], ...] = (
    (UploadTooLargeError, 413),
    (UnsupportedMediaTypeError, 415),
    (NotFoundError, 404),
    (EmptyUploadError, 422),
    (MediaTypeMismatchError, 422),
    (InvalidTextEncodingError, 422),
    (InvalidFilenameError, 422),
)


def error_response(
    status: int,
    code: str,
    message: str,
    headers: Mapping[str, str] | None = None,
    detail: Mapping[str, str] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {
        "code": code,
        "message": message,
        "request_id": str(uuid.uuid4()),
        "retryable": status in _RETRYABLE,
    }
    if detail:
        error["detail"] = dict(detail)
    return JSONResponse({"error": error}, status_code=status, headers=dict(headers) if headers else None)


def api_error(
    status: int,
    code: str,
    message: str,
    headers: Mapping[str, str] | None = None,
    detail: Mapping[str, str] | None = None,
) -> HTTPException:
    """An HTTPException whose detail carries the stable code; the handler builds the envelope.

    ``detail`` is an optional machine-readable object of fixed codes (never user input).
    """
    payload: dict[str, Any] = {"code": code, "message": message}
    if detail:
        payload["detail"] = dict(detail)
    return HTTPException(status_code=status, detail=payload, headers=dict(headers) if headers else None)


async def _http_exception(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)
    detail = exc.detail
    if isinstance(detail, dict) and "code" in detail and "message" in detail:
        extra = detail.get("detail")
        return error_response(
            exc.status_code,
            str(detail["code"]),
            str(detail["message"]),
            exc.headers,
            extra if isinstance(extra, dict) else None,
        )
    return error_response(exc.status_code, f"http_{exc.status_code}", "request failed", exc.headers)


def _is_too_large(err: Mapping[str, Any]) -> bool:
    loc = err.get("loc") or ()
    return (
        err.get("type") == "value_error"
        and str((err.get("ctx") or {}).get("error")) == "pipeline_too_large"
        and bool(loc)
        and loc[0] == "body"
    )


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    if any(_is_too_large(err) for err in exc.errors()):
        return error_response(422, "pipeline_too_large", "pipeline too large")
    return error_response(422, "validation_error", "request validation failed")


async def _intake_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, IntakeError)
    if isinstance(exc, ObjectStoreError):
        return error_response(500, "object_store_error", "storage failure")
    for kind, status in _INTAKE_STATUS:
        if isinstance(exc, kind):
            return error_response(status, exc.code, exc.message)
    return error_response(422, exc.code, exc.message)


async def _anchor_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AnchorError)
    return error_response(422, exc.code, exc.code.replace("_", " "))


_RUN_CONTROL_MESSAGES = {
    "paid_calls_off": "Paid online models are off, so this question cannot use them.",
    "file_text_not_allowed": "Sending file text to online models is off.",
    "question_cap_reached": "This question could cost more than your limit per question.",
    "control_locked": "An admin locked this setting.",
}


async def _run_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RunError)
    if exc.code == "too_many_runs":
        return error_response(429, exc.code, "too many runs")
    if exc.code == "run_timeout":
        return error_response(503, exc.code, "run timed out")
    if exc.code == "stream_incomplete":  # provider fault, not a client error; in streams it is a run_failed code
        return error_response(502, exc.code, "provider stream incomplete")
    if exc.code == "monthly_cap_reached":
        return error_response(409, exc.code, "This month's spending limit is reached, so paid steps are stopped.")
    if exc.code == "cost_unbounded":
        return error_response(
            409, exc.code, "The most this question could cost is not known, so paid steps are stopped."
        )
    if exc.code in _RUN_CONTROL_MESSAGES:
        return error_response(409, exc.code, _RUN_CONTROL_MESSAGES[exc.code])
    return error_response(422, exc.code, exc.code.replace("_", " "))


async def _indexing_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, IndexingError)
    if exc.code in ("not_ready", "incompatible_embedding"):
        return error_response(409, exc.code, exc.code.replace("_", " "))
    return error_response(422, exc.code, exc.code.replace("_", " "))


_CONTROLS_STATUS = {
    "unknown_control": (404, "This setting does not exist."),
    "invalid_control_value": (422, "This value is not allowed for this setting."),
    "overlap_too_large": (422, "The overlap is too large for the piece size."),
    "not_user_overridable": (422, "Only an admin can change this setting."),
    "above_project_limit": (422, "This value is above the project limit."),
    "forbidden": (403, "You are not allowed to change this."),
    "control_locked": (403, "An admin locked this setting."),
}


async def _controls_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ControlsError)
    status, message = _CONTROLS_STATUS.get(exc.code, (422, "This setting cannot be changed."))
    return error_response(status, exc.code if exc.code in _CONTROLS_STATUS else "invalid_control_value", message)


async def _budget_error(_: Request, __: Exception) -> JSONResponse:
    return error_response(409, "budget_exceeded", "run budget exceeded")


async def _provider_error(_: Request, __: Exception) -> JSONResponse:
    return error_response(503, "provider_unavailable", "model provider unavailable")


async def _settings_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, SettingsError)
    if exc.code == "store_unavailable":
        return error_response(503, "settings_unavailable", "settings unavailable")
    return error_response(500, "settings_invalid", "settings invalid")


async def _prompt_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, PromptError)
    if exc.code in ("store_unavailable", "no_active_template"):
        return error_response(503, "prompt_unavailable", "prompt template unavailable")
    return error_response(500, "prompt_invalid", "prompt template invalid")


async def _pipeline_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, PipelineError)
    return error_response(409, exc.code, exc.code.replace("_", " "))


async def _store_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StoreError)
    if exc.code == "store_unavailable":
        return error_response(503, "storage_unavailable", "storage unavailable")
    return error_response(500, "storage_error", "storage error")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _http_exception)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(IntakeError, _intake_error)
    app.add_exception_handler(AnchorError, _anchor_error)
    app.add_exception_handler(RunError, _run_error)
    app.add_exception_handler(IndexingError, _indexing_error)
    app.add_exception_handler(ControlsError, _controls_error)
    app.add_exception_handler(BudgetError, _budget_error)
    app.add_exception_handler(ProviderError, _provider_error)
    app.add_exception_handler(SettingsError, _settings_error)
    app.add_exception_handler(PromptError, _prompt_error)
    app.add_exception_handler(PipelineError, _pipeline_error)
    app.add_exception_handler(StoreError, _store_error)
