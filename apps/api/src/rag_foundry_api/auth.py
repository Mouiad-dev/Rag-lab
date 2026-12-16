"""Request authentication (ADR-0030): bearer parsing, an authenticator chain and the dev authenticator.

The credential and the Authorization header are never logged or echoed. An expired session token is correctly
signed and is not a guessing attempt; the web client uses ``auth_expired`` to refresh it.

Password-change gate (ADR-0033 D9): when an authenticator returns a context with ``must_change_password`` set,
only ``GET /api/v1/auth/me``, ``POST /api/v1/auth/password`` and ``POST /api/v1/auth/logout`` are served (matched
exactly on the route path and method); every other route answers 403 ``password_change_required``. Token, OIDC
and dev contexts never set the flag, so they are unaffected. The logout entry is documentation only: logout has
no Auth dependency (it works from the refresh cookie), so the gate never runs for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Literal, Protocol

from fastapi import Depends, Request
from rag_foundry_domain import LOCAL_DEV_SCOPE, NotFoundError, Scope

from rag_foundry_api.auth_rate_limit import FailedAuthLimiter
from rag_foundry_api.deps import ClockDep, SettingsDep
from rag_foundry_api.errors import api_error

_MAX_HEADER_BYTES = 8 * 1024
_WWW_AUTHENTICATE = {"WWW-Authenticate": "Bearer"}
_PASSWORD_GATE_ALLOWED = frozenset(
    {
        ("GET", "/api/v1/auth/me"),
        ("POST", "/api/v1/auth/password"),
        ("POST", "/api/v1/auth/logout"),
    }
)


@dataclass(frozen=True)
class AuthContext:
    tenant_id: str
    project_ids: tuple[str, ...]
    actor_id: str
    mode: Literal["dev", "token", "oidc", "session"] = "token"
    roles: frozenset[str] = field(default_factory=frozenset)
    session_id: str | None = None
    must_change_password: bool = False
    display_name: str | None = None

    def scope_for(self, project_id: str) -> Scope:
        """Out-of-scope and unknown projects raise the same NotFoundError."""
        if project_id not in self.project_ids:
            raise NotFoundError()
        return Scope(tenant_id=self.tenant_id, project_id=project_id)

    def scopes(self) -> list[Scope]:
        return [Scope(tenant_id=self.tenant_id, project_id=p) for p in sorted(self.project_ids)]


class CredentialExpired(Exception):
    """A correctly signed credential whose access lifetime has elapsed."""


class Authenticator(Protocol):
    async def authenticate(self, credential: str, now: datetime) -> AuthContext | None: ...


class DevAuthenticator:
    """Dev mode only: the reserved ``local-dev`` actor (ADR-0030 D7)."""

    async def authenticate(self, credential: str, now: datetime) -> AuthContext | None:
        return _dev_context()


def _dev_context() -> AuthContext:
    return AuthContext(
        tenant_id=LOCAL_DEV_SCOPE.tenant_id,
        project_ids=(LOCAL_DEV_SCOPE.project_id,),
        actor_id="local-dev",
        mode="dev",
        roles=frozenset({"admin"}),
    )


def parse_bearer(header: str | None) -> str:
    """Return the single credential of ``Bearer <credential>`` or raise ValueError (no values in the message)."""
    if not header or len(header.encode("utf-8", "replace")) > _MAX_HEADER_BYTES:
        raise ValueError("invalid authorization header")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in header) or "," in header:
        raise ValueError("invalid authorization header")
    parts = header.split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise ValueError("invalid authorization header")
    return parts[1]


def _enforce_password_gate(request: Request, context: AuthContext) -> None:
    if not context.must_change_password:
        return
    route = request.scope.get("route")
    route_path = getattr(route, "path", None)
    if (request.method, route_path) not in _PASSWORD_GATE_ALLOWED:
        raise api_error(403, "password_change_required", "password change required")


async def get_auth_context(request: Request, settings: SettingsDep, clock: ClockDep) -> AuthContext:
    if settings.auth_mode == "dev":
        return _dev_context()
    authenticators = getattr(request.app.state, "authenticators", ())
    if not authenticators:
        raise api_error(401, "auth_not_configured", "authentication is not configured", _WWW_AUTHENTICATE)
    header = request.headers.get("authorization")
    if header is None:
        raise api_error(401, "auth_required", "authentication required", _WWW_AUTHENTICATE)
    from rag_foundry_api.tokens import TOKEN_RE  # tokens imports this module

    limiter: FailedAuthLimiter | None = getattr(request.app.state, "auth_limiter", None)
    ip = request.client.host if request.client else "unknown"  # X-Forwarded-For is deliberately ignored
    try:
        credential = parse_bearer(header)
    except ValueError:
        credential = None
    match = TOKEN_RE.fullmatch(credential) if credential is not None else None
    prefix = match.group(1) if match else None
    if limiter is not None:
        retry_after = limiter.check(ip, prefix)
        if retry_after is not None:
            raise api_error(429, "auth_rate_limited", "too many failed attempts", {"Retry-After": str(retry_after)})
    if credential is not None:
        now = clock()
        for authenticator in authenticators:
            try:
                context = await authenticator.authenticate(credential, now)
            except CredentialExpired:
                raise api_error(401, "auth_expired", "authentication expired", _WWW_AUTHENTICATE) from None
            if context is not None:
                _enforce_password_gate(request, context)
                return context
    if limiter is not None:
        limiter.record_failure(ip, prefix)
    raise api_error(401, "auth_invalid", "authentication failed", _WWW_AUTHENTICATE)


Auth = Annotated[AuthContext, Depends(get_auth_context)]
