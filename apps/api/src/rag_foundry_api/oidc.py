"""Optional OIDC JWT authenticator (ADR-0030, P10.1b-07).

Off unless all OIDC settings are set. ``jwt`` (PyJWT, the ``oidc`` extra) is imported lazily so a plain install
never loads it. Scope comes only from the operator's mapping file; scope-like claims in the token are ignored.
Tokens and claim values are never logged and never put into error messages.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from rag_foundry_core.settings import Settings
from rag_foundry_domain.auth import RESERVED_ACTOR, ROLES, check_actor, check_uuid4

from rag_foundry_api.auth import AuthContext

JWKS_MAX_BYTES = 64 * 1024
JWKS_TIMEOUT_S = 5.0
LEEWAY_S = 60
MAPPING_VERSION = 1
_MAPPING_MAX_BYTES = 256 * 1024

JwksFetch = Callable[[], Awaitable[dict[str, Any]]]


class OidcConfigError(ValueError):
    """Invalid OIDC configuration or mapping file (message never carries values)."""


class JwksFetchError(RuntimeError):
    pass


def make_http_fetch(url: str, transport: httpx.AsyncBaseTransport | None = None) -> JwksFetch:
    """Fetch the JWKS: https URL from config, no redirects, 5 s timeout, streamed read capped at 64 KiB."""

    async def fetch() -> dict[str, Any]:
        try:
            # httpx timeouts are per phase; the overall bound stops a slow-drip endpoint.
            async with asyncio.timeout(JWKS_TIMEOUT_S):
                async with (
                    httpx.AsyncClient(timeout=JWKS_TIMEOUT_S, follow_redirects=False, transport=transport) as client,
                    client.stream("GET", url) as response,
                ):
                    if response.status_code != 200:
                        raise JwksFetchError("jwks fetch failed")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > JWKS_MAX_BYTES:
                            raise JwksFetchError("jwks response too large")
        except (httpx.HTTPError, TimeoutError):
            raise JwksFetchError("jwks fetch failed") from None
        try:
            data = json.loads(bytes(body))
        except ValueError:
            raise JwksFetchError("jwks is not valid json") from None
        if not isinstance(data, dict):
            raise JwksFetchError("jwks is not an object")
        return data

    return fetch


class JwksCache:
    """Keys by ``kid``. TTL 600 s; unknown ``kid`` refreshes at most once per ``min_refresh_s``.

    After a failed fetch the last good set is kept until ``2 * ttl_s`` since it was fetched, then lookups fail closed.
    """

    def __init__(
        self,
        fetch: JwksFetch,
        clock: Callable[[], float] = time.monotonic,
        ttl_s: float = 600,
        min_refresh_s: float = 60,
    ) -> None:
        self._fetch = fetch
        self._clock = clock
        self._ttl_s = ttl_s
        self._min_refresh_s = min_refresh_s
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None
        self._last_attempt: float | None = None
        self._lock = asyncio.Lock()

    async def get_key(self, kid: str) -> Any | None:
        async with self._lock:
            now = self._clock()
            have = self._fetched_at is not None
            expired = have and now - self._fetched_at > self._ttl_s  # type: ignore[operator]
            wanted = (not have) or expired or kid not in self._keys
            allowed = self._last_attempt is None or now - self._last_attempt >= self._min_refresh_s
            if wanted and allowed:
                await self._refresh(now)
            if self._fetched_at is None or self._clock() - self._fetched_at > self._ttl_s * 2:
                return None
            return self._keys.get(kid)

    async def _refresh(self, now: float) -> None:
        self._last_attempt = now
        try:
            document = await self._fetch()
            keys = _parse_jwks(document)
        except Exception:
            return  # keep the last good set; staleness is enforced by the caller
        self._keys = keys
        self._fetched_at = now


def _parse_jwks(document: dict[str, Any]) -> dict[str, Any]:
    import jwt

    raw_keys = document.get("keys")
    if not isinstance(raw_keys, list):
        raise JwksFetchError("jwks has no keys")
    keys: dict[str, Any] = {}
    for item in raw_keys:
        if not isinstance(item, dict) or not isinstance(item.get("kid"), str):
            continue
        if item.get("use") not in (None, "sig"):
            continue
        try:
            keys[item["kid"]] = jwt.PyJWKSet.from_dict({"keys": [item]}).keys[0]
        except jwt.PyJWTError:
            continue  # unusable key (unsupported type or malformed): skipped, never trusted
    return keys


@dataclass(frozen=True)
class MappingEntry:
    sub: str | None
    claim: str | None
    value: str | None
    actor_id: str
    tenant_id: str
    project_ids: tuple[str, ...]
    role: str

    def matches(self, claims: dict[str, Any]) -> bool:
        if self.sub is not None:
            return claims.get("sub") == self.sub
        found = claims.get(self.claim or "")
        if isinstance(found, list):
            return self.value in found
        return isinstance(found, str) and found == self.value


class OidcMapping:
    def __init__(self, entries: tuple[MappingEntry, ...]) -> None:
        self._entries = entries

    @classmethod
    def load(cls, path: Path) -> OidcMapping:
        try:
            if path.stat().st_size > _MAPPING_MAX_BYTES:
                raise OidcConfigError("oidc mapping file is too large")
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError:
            raise OidcConfigError("oidc mapping file cannot be read") from None
        except ValueError as exc:
            if isinstance(exc, OidcConfigError):
                raise
            raise OidcConfigError("oidc mapping file is not valid json") from None
        return cls.from_data(data)

    @classmethod
    def from_data(cls, data: object) -> OidcMapping:
        if not isinstance(data, dict) or set(data) != {"version", "entries"} or data["version"] != MAPPING_VERSION:
            raise OidcConfigError("oidc mapping must be {version: 1, entries: [...]}")
        raw_entries = data["entries"]
        if not isinstance(raw_entries, list):
            raise OidcConfigError("oidc mapping entries must be a list")
        return cls(tuple(_parse_entry(item) for item in raw_entries))

    def resolve(self, claims: dict[str, Any]) -> MappingEntry | None:
        matched = [entry for entry in self._entries if entry.matches(claims)]
        return matched[0] if len(matched) == 1 else None  # more than one match fails closed


def _parse_entry(item: object) -> MappingEntry:
    fields = {"match", "actor_id", "tenant_id", "project_ids", "role"}
    if not isinstance(item, dict) or set(item) != fields:
        raise OidcConfigError("oidc mapping entry has missing or unknown fields")
    match = item["match"]
    sub: str | None = None
    claim: str | None = None
    value: str | None = None
    if isinstance(match, dict) and set(match) == {"sub"} and _plain_str(match["sub"]):
        sub = match["sub"]
    elif (
        isinstance(match, dict)
        and set(match) == {"claim", "value"}
        and _plain_str(match["claim"])
        and _plain_str(match["value"])
    ):
        claim, value = match["claim"], match["value"]
    else:
        raise OidcConfigError("oidc mapping entry has an invalid match")
    try:
        actor_id = check_actor(item["actor_id"])
        if actor_id == RESERVED_ACTOR:
            raise ValueError("reserved actor")
        tenant_id = check_uuid4(item["tenant_id"])
        projects = item["project_ids"]
        if not isinstance(projects, list) or not projects:
            raise ValueError("projects")
        project_ids = tuple(check_uuid4(p) for p in projects)
        if len(set(project_ids)) != len(project_ids):
            raise ValueError("projects")
        role = item["role"]
        if role not in ROLES:
            raise ValueError("role")
    except ValueError:
        raise OidcConfigError("oidc mapping entry has an invalid actor, tenant, project or role") from None
    return MappingEntry(sub, claim, value, actor_id, tenant_id, project_ids, role)


def _plain_str(value: object) -> bool:
    return isinstance(value, str) and bool(value) and len(value) <= 512


class OidcAuthenticator:
    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        algorithms: tuple[str, ...],
        keys: JwksCache,
        mapping: OidcMapping,
    ) -> None:
        self._issuer = issuer
        self._audience = audience
        self._algorithms = list(algorithms)
        self._keys = keys
        self._mapping = mapping

    async def authenticate(self, credential: str, now: datetime) -> AuthContext | None:
        import jwt

        try:
            header = jwt.get_unverified_header(credential)
            alg = header.get("alg")
            kid = header.get("kid")
            if not isinstance(alg, str) or alg not in self._algorithms or not isinstance(kid, str) or not kid:
                return None
            key = await self._keys.get_key(kid)
            if key is None:
                return None
            # PyJWK binds the key to its own algorithm, so a header alg that does not fit the key is rejected.
            claims = jwt.decode(
                credential,
                key,
                algorithms=self._algorithms,
                audience=self._audience,
                issuer=self._issuer,
                leeway=LEEWAY_S,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError:  # includes InvalidKeyError/PyJWKError: never a 500; the exception is not logged
            return None
        if not isinstance(claims.get("sub"), str) or not claims["sub"]:
            return None
        entry = self._mapping.resolve(claims)
        if entry is None:
            return None
        return AuthContext(
            tenant_id=entry.tenant_id,
            project_ids=entry.project_ids,
            actor_id=entry.actor_id,
            mode="oidc",
            roles=frozenset({entry.role}),
        )


def oidc_configured(settings: Settings) -> bool:
    return settings.oidc_issuer is not None


def build_oidc_authenticator(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> OidcAuthenticator:
    """Build from settings. Fails with ``oidc_unavailable`` when the ``oidc`` extra is not installed."""
    try:
        import jwt  # noqa: F401
    except ImportError:
        raise RuntimeError("oidc_unavailable: install the rag-foundry-api[oidc] extra") from None
    assert settings.oidc_issuer and settings.oidc_audience and settings.oidc_jwks_url and settings.oidc_mapping_file
    return OidcAuthenticator(
        issuer=settings.oidc_issuer,
        audience=settings.oidc_audience,
        algorithms=settings.oidc_algorithms,
        keys=JwksCache(make_http_fetch(settings.oidc_jwks_url, transport)),
        mapping=OidcMapping.load(settings.oidc_mapping_file),
    )
