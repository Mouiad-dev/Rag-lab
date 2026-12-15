"""Short lived, revocable browser access tokens (ADR-0033 D3-D4)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import jwt
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_domain.users import User

from rag_foundry_api.auth import AuthContext, CredentialExpired

ACCESS_TTL = timedelta(minutes=15)
LEEWAY_S = 5


def issue_access_token(
    user: User,
    session_id: str,
    now: datetime,
    secret: str,
    issuer: str,
    audience: str,
) -> tuple[str, int]:
    issued_at = int(now.timestamp())
    expires_at = int((now + ACCESS_TTL).timestamp())
    claims = {
        "sub": user.id,
        "tid": user.tenant_id,
        "roles": [user.role],
        "projects": list(user.project_ids),
        "sid": session_id,
        "jti": str(uuid.uuid4()),
        "iat": issued_at,
        "exp": expires_at,
        "iss": issuer,
        "aud": audience,
    }
    token = jwt.encode(claims, secret, algorithm="HS256", headers={"alg": "HS256"})
    return token, int(ACCESS_TTL.total_seconds())


class JwtSessionAuthenticator:
    def __init__(self, uow_factory: UnitOfWorkFactory, secret: str, issuer: str, audience: str) -> None:
        self._uow = uow_factory
        self._secret = secret
        self._issuer = issuer
        self._audience = audience

    async def authenticate(self, credential: str, now: datetime) -> AuthContext | None:
        if credential.startswith("ragf_") or credential.count(".") != 2:
            return None
        try:
            header = jwt.get_unverified_header(credential)
            if header.get("alg") != "HS256":
                return None
            claims = jwt.decode(
                credential,
                self._secret,
                algorithms=["HS256"],
                audience=self._audience,
                issuer=self._issuer,
                options={
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                    "require": ["exp", "iat", "iss", "aud", "sub", "jti", "sid", "tid"],
                },
            )
        except jwt.PyJWTError:
            return None

        exp = claims.get("exp")
        iat = claims.get("iat")
        sub = claims.get("sub")
        tenant_id = claims.get("tid")
        session_id = claims.get("sid")
        if type(exp) is not int or type(iat) is not int:
            return None
        if not all(isinstance(value, str) and value for value in (sub, tenant_id, session_id)):
            return None
        now_timestamp = now.timestamp()
        if now_timestamp > exp + LEEWAY_S:
            raise CredentialExpired
        if iat > now_timestamp + LEEWAY_S:
            return None

        try:
            async with self._uow(read_only=True) as unit:
                user = await unit.users.get(tenant_id, sub)
                family_active = await unit.refresh_tokens.family_active(tenant_id, session_id, now)
        except NotFoundError:
            return None
        if not isinstance(user, User) or user.disabled or not family_active:
            return None
        if iat < int(user.password_changed_at.timestamp()):
            return None
        return AuthContext(
            tenant_id=user.tenant_id,
            project_ids=user.project_ids,
            actor_id=user.username,
            mode="session",
            roles=frozenset({user.role}),
            session_id=session_id,
            must_change_password=user.must_change_password,
            display_name=user.display_name,
        )
