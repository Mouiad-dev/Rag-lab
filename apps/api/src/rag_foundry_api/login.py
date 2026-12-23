"""Username/password login and rotating browser sessions (ADR-0033 D5-D8).

Two tabs refreshing with the same cookie at once count as reuse and sign the user out.
P11.2 must send one refresh at a time across tabs (single flight).
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import timedelta

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.auth import AuthAuditEntry
from rag_foundry_domain.documents import new_id
from rag_foundry_domain.users import RefreshToken, User, normalize_username

from rag_foundry_api.approvals import ClockDep
from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import SettingsDep, UowDep
from rag_foundry_api.errors import api_error
from rag_foundry_api.passwords import PasswordPolicyError, PasswordService

_log = logging.getLogger(__name__)
_COOKIE = "ragf_refresh"
_COOKIE_PATH = "/api/v1/auth"
_CSRF_HEADER = "X-RAG-Foundry-CSRF"
_CSRF_VALUE = "1"
_SESSION_TTL = timedelta(hours=12)
_PERSISTENT_TTL = timedelta(days=7)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)
    stay_signed_in: bool = False


class LoginView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: str
    expires_in: int
    must_change_password: bool


def _csrf(request: Request) -> None:
    if request.headers.get(_CSRF_HEADER) != _CSRF_VALUE:
        raise api_error(403, "csrf_required", "CSRF header required")


def _configured(request: Request, settings: SettingsDep, uow: UowDep):
    if settings.auth_mode == "dev":
        raise api_error(409, "login_dev_mode", "login is unavailable in dev mode")
    if settings.jwt_secret is None or uow is None:
        raise api_error(503, "login_not_configured", "login is not configured")
    return uow, settings.jwt_secret.get_secret_value()


def _set_cookie(response: Response, raw: str, persistent: bool, max_age: int | None = None) -> None:
    response.set_cookie(
        _COOKIE,
        raw,
        max_age=max_age if persistent else None,
        httponly=True,
        secure=True,
        samesite="Strict",
        path=_COOKIE_PATH,
    )


def _clear_cookie(response: Response) -> str:
    response.set_cookie(
        _COOKIE,
        "",
        max_age=0,
        httponly=True,
        secure=True,
        samesite="Strict",
        path=_COOKIE_PATH,
    )
    return response.headers["set-cookie"]


def _new_refresh(user: User, family_id: str, raw: str, created_at, expires_at, persistent: bool) -> RefreshToken:
    return RefreshToken(
        id=new_id(),
        family_id=family_id,
        tenant_id=user.tenant_id,
        user_id=user.id,
        sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        persistent=persistent,
        created_at=created_at,
        expires_at=expires_at,
    )


def _access(user: User, family_id: str, now, secret: str, settings: SettingsDep) -> LoginView:
    # Imported here so pyjwt loads only when sessions are used (see test_oidc_authenticator).
    from rag_foundry_api.sessions import issue_access_token

    token, expires_in = issue_access_token(
        user,
        family_id,
        now,
        secret,
        settings.jwt_issuer,
        settings.jwt_audience,
    )
    return LoginView(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        must_change_password=user.must_change_password,
    )


async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    settings: SettingsDep,
    uow: UowDep,
    clock: ClockDep,
) -> LoginView:
    _csrf(request)
    factory, secret = _configured(request, settings, uow)
    ip = request.client.host if request.client else "unknown"
    lowered = body.username.strip().lower()
    limiter = request.app.state.login_limiter
    retry_after = limiter.check(ip, "user:" + lowered)
    if retry_after is not None:
        _log.info("auth login_rate_limited")
        raise api_error(
            429,
            "auth_rate_limited",
            "too many failed attempts",
            {"Retry-After": str(retry_after)},
        )

    try:
        username = normalize_username(body.username)
    except ValueError:
        username = None
    async with factory(read_only=True) as unit:
        user = await unit.users.find_by_username(username) if username is not None else None
    passwords: PasswordService = request.app.state.password_service
    if user is None:
        passwords.dummy_verify(body.password)
        valid = False
    else:
        valid = passwords.verify(user.password_hash, body.password)
        valid = valid and not user.disabled
    if not valid:
        limiter.record_failure(ip, "user:" + lowered)
        _log.info("auth login_failed")
        raise api_error(401, "login_failed", "username or password is wrong")

    now = clock()
    persistent = body.stay_signed_in
    expires_at = now + (_PERSISTENT_TTL if persistent else _SESSION_TTL)
    family_id = str(uuid.uuid4())
    raw = secrets.token_urlsafe(32)
    async with factory() as unit:
        if passwords.needs_rehash(user.password_hash):
            user = await unit.users.replace_hash(user.tenant_id, user.id, passwords.hash(body.password))
        user = await unit.users.record_login(user.tenant_id, user.id, now)
        await unit.refresh_tokens.create(_new_refresh(user, family_id, raw, now, expires_at, persistent))
        await unit.commit()
    response.headers["Cache-Control"] = "no-store"
    _set_cookie(response, raw, persistent, int((expires_at - now).total_seconds()))
    _log.info("auth login_ok user=%s", user.id)
    return _access(user, family_id, now, secret, settings)


async def refresh(
    request: Request,
    response: Response,
    settings: SettingsDep,
    uow: UowDep,
    clock: ClockDep,
) -> LoginView:
    _csrf(request)
    factory, secret = _configured(request, settings, uow)
    raw = request.cookies.get(_COOKIE)
    now = clock()
    outcome = "invalid"
    user = None
    family_id = None
    row_persistent = False
    expires_at = now
    async with factory() as unit:
        row = None
        if raw:
            row = await unit.refresh_tokens.find_by_digest(hashlib.sha256(raw.encode("utf-8")).hexdigest())
        if row is not None:
            if row.used_at is not None or row.revoked_at is not None:
                await unit.refresh_tokens.revoke_family(row.tenant_id, row.family_id, now)
                _log_reuse(row.family_id, row.used_at is not None and row.revoked_at is None)
                outcome = "invalid"
                await unit.commit()
            elif row.expires_at <= now:
                await unit.refresh_tokens.revoke_family(row.tenant_id, row.family_id, now)
                await unit.commit()
            else:
                try:
                    candidate = await unit.users.get(row.tenant_id, row.user_id)
                except NotFoundError:
                    candidate = None
                if candidate is None or candidate.disabled:
                    await unit.refresh_tokens.revoke_family(row.tenant_id, row.family_id, now)
                    await unit.commit()
                elif not await unit.refresh_tokens.mark_used(row.tenant_id, row.id, now):
                    await unit.refresh_tokens.revoke_family(row.tenant_id, row.family_id, now)
                    _log_reuse(row.family_id, True)
                    await unit.commit()
                else:
                    successor_raw = secrets.token_urlsafe(32)
                    await unit.refresh_tokens.create(
                        _new_refresh(candidate, row.family_id, successor_raw, now, row.expires_at, row.persistent)
                    )
                    await unit.commit()
                    user = candidate
                    family_id = row.family_id
                    row_persistent = row.persistent
                    expires_at = row.expires_at
                    raw = successor_raw
                    outcome = "ok"
        else:
            await unit.commit()
    if outcome != "ok" or user is None or family_id is None:
        clear_cookie = _clear_cookie(response)
        raise api_error(401, "refresh_invalid", "refresh token is invalid", {"Set-Cookie": clear_cookie})
    response.headers["Cache-Control"] = "no-store"
    _set_cookie(
        response,
        raw,
        row_persistent,
        int((expires_at - now).total_seconds()),
    )
    return _access(user, family_id, now, secret, settings)


def _log_reuse(family_id: str, real_reuse: bool) -> None:
    message = "auth refresh_reuse family=%s"
    if real_reuse:
        _log.warning(message, family_id)
    else:
        _log.info(message, family_id)


async def logout(
    request: Request,
    response: Response,
    settings: SettingsDep,
    uow: UowDep,
    clock: ClockDep,
) -> Response:
    _csrf(request)
    factory, _ = _configured(request, settings, uow)
    raw = request.cookies.get(_COOKIE)
    async with factory() as unit:
        if raw:
            row = await unit.refresh_tokens.find_by_digest(hashlib.sha256(raw.encode("utf-8")).hexdigest())
            if row is not None:
                await unit.refresh_tokens.revoke_family(row.tenant_id, row.family_id, clock())
        await unit.commit()
    _clear_cookie(response)
    response.status_code = 204
    return response


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    auth: Auth,
    settings: SettingsDep,
    uow: UowDep,
    clock: ClockDep,
) -> Response:
    """Change the caller's own password.

    The caller's current access token may still pass when it was issued in the same second as the change
    (``iat`` is compared to the second-precision ``password_changed_at``). Revoking every other refresh family
    is the real control. The kept family still refreshes, so the client calls ``/api/v1/auth/refresh`` next.
    """
    _csrf(request)
    if auth.mode != "session" or auth.session_id is None:
        raise api_error(409, "password_change_session_only", "only signed-in users have a password")
    factory, _ = _configured(request, settings, uow)
    ip = request.client.host if request.client else "unknown"
    key = "user:" + auth.actor_id
    limiter = request.app.state.login_limiter
    retry_after = limiter.check(ip, key)
    if retry_after is not None:
        _log.info("auth password_change_rate_limited")
        raise api_error(
            429,
            "auth_rate_limited",
            "too many failed attempts",
            {"Retry-After": str(retry_after)},
        )
    async with factory(read_only=True) as unit:
        user = await unit.users.find_by_username(auth.actor_id)
    if user is None or user.tenant_id != auth.tenant_id or user.disabled:
        raise api_error(401, "auth_invalid", "authentication failed", {"WWW-Authenticate": "Bearer"})
    passwords: PasswordService = request.app.state.password_service
    if not passwords.verify(user.password_hash, body.current_password):
        limiter.record_failure(ip, key)
        _log.info("auth password_change_failed user=%s", user.id)
        raise api_error(401, "password_wrong", "current password is wrong")
    if body.new_password == body.current_password:
        raise api_error(422, "password_policy", "password does not meet the policy", detail={"reason": "same_as_old"})
    try:
        passwords.check_policy(body.new_password, user.username)
    except PasswordPolicyError as error:
        raise api_error(
            422, "password_policy", "password does not meet the policy", detail={"reason": error.code}
        ) from None
    now = clock().replace(microsecond=0)
    async with factory() as unit:
        await unit.users.set_password(user.tenant_id, user.id, passwords.hash(body.new_password), False, now)
        await unit.refresh_tokens.revoke_user(user.tenant_id, user.id, now, keep_family=auth.session_id)
        await unit.auth_audit.append(
            AuthAuditEntry(
                id=new_id(),
                tenant_id=user.tenant_id,
                action="password_changed",
                actor=user.username,
                at=now,
                user_id=user.id,
            )
        )
        await unit.commit()
    _log.info("auth password_changed user=%s", user.id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def register_login_routes(app: FastAPI) -> None:
    base = "/api/v1/auth"
    app.add_api_route(base + "/password", change_password, methods=["POST"], response_model=None, status_code=204)
    app.add_api_route(base + "/login", login, methods=["POST"], response_model=LoginView)
    app.add_api_route(base + "/refresh", refresh, methods=["POST"], response_model=LoginView)
    app.add_api_route(base + "/logout", logout, methods=["POST"], response_model=None, status_code=204)
