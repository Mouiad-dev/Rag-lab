"""Admin user API (ADR-0033 D1, D9): list, add, edit, reset password, disable and enable users.

Tenant scope and the project subset rule come only from ``AuthContext``. A temporary password appears only in the
response body of create or reset (``Cache-Control: no-store``); it is never stored in plain form, logged or audited.
"""

from __future__ import annotations

import dataclasses
import logging
import re
from datetime import datetime
from typing import Literal

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.auth import AuthAuditEntry
from rag_foundry_domain.documents import new_id
from rag_foundry_domain.users import User, normalize_username

from rag_foundry_api.approvals import ClockDep
from rag_foundry_api.auth import Auth, AuthContext
from rag_foundry_api.deps import UowDep
from rag_foundry_api.errors import api_error
from rag_foundry_api.passwords import PasswordPolicyError, PasswordService

_log = logging.getLogger(__name__)
_NOT_FOUND = (404, "not_found", "not found")
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class UserView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    username: str
    display_name: str
    role: Literal["member", "admin"]
    project_ids: list[str]
    disabled: bool
    must_change_password: bool
    created_at: datetime
    created_by: str
    password_changed_at: datetime
    last_login_at: datetime | None


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=80)
    role: Literal["member", "admin"]
    project_ids: list[str] = Field(min_length=1, max_length=100)
    password: str | None = Field(default=None, min_length=1, max_length=1024)


class CreatedUserView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user: UserView
    temporary_password: str | None


class UpdateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    role: Literal["member", "admin"] | None = None
    project_ids: list[str] | None = Field(default=None, min_length=1, max_length=100)


class TemporaryPasswordView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temporary_password: str


def _view(row: User) -> UserView:
    return UserView(
        id=row.id,
        username=row.username,
        display_name=row.display_name,
        role=row.role,  # type: ignore[arg-type]
        project_ids=list(row.project_ids),
        disabled=row.disabled,
        must_change_password=row.must_change_password,
        created_at=row.created_at,
        created_by=row.created_by,
        password_changed_at=row.password_changed_at,
        last_login_at=row.last_login_at,
    )


def _require_admin(auth: AuthContext) -> None:
    if "admin" not in auth.roles:
        raise api_error(403, "admin_required", "admin role required")


def _require_writable(auth: AuthContext) -> None:
    if auth.mode == "dev":
        raise api_error(409, "admin_users_dev_mode", "users cannot be changed in dev mode")


def _visible(auth: AuthContext, row: User) -> bool:
    return set(row.project_ids) <= set(auth.project_ids)


def _is_self(auth: AuthContext, row: User) -> bool:
    return auth.mode == "session" and row.username == auth.actor_id


def _require_uow(uow: UowDep):
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return uow


def _audit(auth: AuthContext, action: str, user_id: str, now: datetime) -> AuthAuditEntry:
    return AuthAuditEntry(
        id=new_id(), tenant_id=auth.tenant_id, action=action, actor=auth.actor_id, at=now, user_id=user_id
    )


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


async def _visible_user(unit, auth: AuthContext, user_id: str) -> User:
    if not _ID.fullmatch(user_id):
        raise NotFoundError()
    row = await unit.users.get(auth.tenant_id, user_id)
    if not _visible(auth, row):
        raise NotFoundError()
    return row


async def list_users(auth: Auth, uow: UowDep) -> list[UserView]:
    _require_admin(auth)
    factory = _require_uow(uow)
    async with factory(read_only=True) as unit:
        rows = await unit.users.list(auth.tenant_id)
    return [_view(row) for row in rows if _visible(auth, row)]


async def create_user(
    body: CreateUserRequest, request: Request, auth: Auth, uow: UowDep, clock: ClockDep, response: Response
) -> CreatedUserView:
    _require_admin(auth)
    _require_writable(auth)
    if not set(body.project_ids) <= set(auth.project_ids):
        raise api_error(403, "admin_scope", "project outside your scope")
    factory = _require_uow(uow)
    try:
        username = normalize_username(body.username)
    except ValueError:
        raise api_error(422, "validation_error", "request validation failed") from None
    passwords: PasswordService = request.app.state.password_service
    if body.password is not None:
        try:
            passwords.check_policy(body.password, username)
        except PasswordPolicyError as error:
            raise api_error(
                422, "password_policy", "password does not meet the policy", detail={"reason": error.code}
            ) from None
        password, temporary = body.password, None
    else:
        password = temporary = passwords.generate_temporary_password()
    now = clock().replace(microsecond=0)
    try:
        row = User(
            id=new_id(),
            tenant_id=auth.tenant_id,
            username=username,
            display_name=body.display_name,
            password_hash=passwords.hash(password),
            role=body.role,
            project_ids=tuple(body.project_ids),
            must_change_password=True,
            created_by=auth.actor_id,
            created_at=now,
            password_changed_at=now,
        )
    except ValueError:
        raise api_error(422, "validation_error", "request validation failed") from None
    taken = api_error(409, "username_taken", "username is not available")
    async with factory() as unit:
        if await unit.users.find_by_username(username) is not None:
            raise taken
        if await unit.tokens.actor_exists(auth.tenant_id, username):
            raise taken
        try:
            await unit.users.create(row)
        except ValueError:
            raise taken from None
        await unit.auth_audit.append(_audit(auth, "user_created", row.id, now))
        await unit.commit()
    _log.info("admin user_created user=%s", row.id)
    _no_store(response)
    return CreatedUserView(user=_view(row), temporary_password=temporary)


async def update_user(user_id: str, body: UpdateUserRequest, auth: Auth, uow: UowDep, clock: ClockDep) -> UserView:
    _require_admin(auth)
    _require_writable(auth)
    factory = _require_uow(uow)
    if body.project_ids is not None and not set(body.project_ids) <= set(auth.project_ids):
        raise api_error(403, "admin_scope", "project outside your scope")
    now = clock().replace(microsecond=0)
    try:
        async with factory() as unit:
            row = await _visible_user(unit, auth, user_id)
            role = body.role if body.role is not None else row.role
            if role != row.role and _is_self(auth, row):
                raise api_error(409, "admin_self_change", "you cannot change your own role")
            try:
                candidate = dataclasses.replace(
                    row,
                    display_name=body.display_name if body.display_name is not None else row.display_name,
                    role=role,
                    project_ids=tuple(body.project_ids) if body.project_ids is not None else row.project_ids,
                )
            except ValueError:
                raise api_error(422, "validation_error", "request validation failed") from None
            if candidate == row:
                return _view(row)
            updated = await unit.users.update_profile(
                auth.tenant_id, row.id, candidate.display_name, candidate.role, candidate.project_ids
            )
            await unit.auth_audit.append(_audit(auth, "user_updated", row.id, now))
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    _log.info("admin user_updated user=%s", updated.id)
    return _view(updated)


async def reset_password(
    user_id: str, request: Request, auth: Auth, uow: UowDep, clock: ClockDep, response: Response
) -> TemporaryPasswordView:
    _require_admin(auth)
    _require_writable(auth)
    factory = _require_uow(uow)
    passwords: PasswordService = request.app.state.password_service
    temporary = passwords.generate_temporary_password()
    now = clock().replace(microsecond=0)
    try:
        async with factory() as unit:
            row = await _visible_user(unit, auth, user_id)
            if _is_self(auth, row):
                raise api_error(409, "admin_self_change", "use the change password route for your own password")
            await unit.users.set_password(auth.tenant_id, row.id, passwords.hash(temporary), True, now)
            await unit.refresh_tokens.revoke_user(auth.tenant_id, row.id, now)
            await unit.auth_audit.append(_audit(auth, "password_reset", row.id, now))
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    _log.info("admin password_reset user=%s", row.id)
    _no_store(response)
    return TemporaryPasswordView(temporary_password=temporary)


async def _set_disabled(user_id: str, disabled: bool, auth: AuthContext, uow: UowDep, clock) -> UserView:
    _require_admin(auth)
    _require_writable(auth)
    factory = _require_uow(uow)
    now = clock().replace(microsecond=0)
    try:
        async with factory() as unit:
            row = await _visible_user(unit, auth, user_id)
            if disabled and _is_self(auth, row):
                raise api_error(409, "admin_self_change", "you cannot disable yourself")
            if row.disabled == disabled:
                return _view(row)
            updated = await unit.users.set_disabled(auth.tenant_id, row.id, disabled)
            if disabled:
                await unit.refresh_tokens.revoke_user(auth.tenant_id, row.id, now)
            action = "user_disabled" if disabled else "user_enabled"
            await unit.auth_audit.append(_audit(auth, action, row.id, now))
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    _log.info("admin %s user=%s", action, updated.id)
    return _view(updated)


async def disable_user(user_id: str, auth: Auth, uow: UowDep, clock: ClockDep) -> UserView:
    return await _set_disabled(user_id, True, auth, uow, clock)


async def enable_user(user_id: str, auth: Auth, uow: UowDep, clock: ClockDep) -> UserView:
    return await _set_disabled(user_id, False, auth, uow, clock)


def register_admin_user_routes(app: FastAPI) -> None:
    base = "/api/v1/admin/users"
    app.add_api_route(base, list_users, methods=["GET"], response_model=list[UserView])
    app.add_api_route(base, create_user, methods=["POST"], response_model=CreatedUserView, status_code=201)
    app.add_api_route(base + "/{user_id}", update_user, methods=["PATCH"], response_model=UserView)
    app.add_api_route(
        base + "/{user_id}/reset-password", reset_password, methods=["POST"], response_model=TemporaryPasswordView
    )
    app.add_api_route(base + "/{user_id}/disable", disable_user, methods=["POST"], response_model=UserView)
    app.add_api_route(base + "/{user_id}/enable", enable_user, methods=["POST"], response_model=UserView)
