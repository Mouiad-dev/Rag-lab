"""API token format, digest and the token authenticator (ADR-0030 D1-D3).

Only the SHA-256 digest is ever stored. A raw token is never logged or returned from here except by `new_token`.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime

from rag_foundry_domain.uow import UnitOfWorkFactory

from rag_foundry_api.auth import AuthContext

TOKEN_RE = re.compile(r"^ragf_([a-z2-7]{8})_[A-Za-z0-9_-]{43}$")
_ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
DEFAULT_DAYS = 90
MAX_DAYS = 365


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> tuple[str, str, str]:
    """Return (token, public_id, sha256 hex)."""
    public_id = "".join(secrets.choice(_ID_ALPHABET) for _ in range(8))
    token = f"ragf_{public_id}_{secrets.token_urlsafe(32)}"
    return token, public_id, digest(token)


def is_token_format(credential: str) -> bool:
    return TOKEN_RE.fullmatch(credential) is not None


class TokenAuthenticator:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Callable[[], datetime] | None = None) -> None:
        self._uow = uow_factory
        self._clock = clock

    async def authenticate(self, credential: str, now: datetime) -> AuthContext | None:
        if not is_token_format(credential):
            return None
        if self._clock is not None:
            now = self._clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        wanted = digest(credential)
        async with self._uow(read_only=True) as uow:
            row = await uow.tokens.find_by_digest(wanted)
        if row is None or not hmac.compare_digest(row.sha256, wanted):
            return None
        if row.revoked_at is not None or now >= row.expires_at:
            return None
        return AuthContext(
            tenant_id=row.tenant_id,
            project_ids=row.project_ids,
            actor_id=row.actor_id,
            mode="token",
            roles=frozenset({row.role}),
        )
