"""Optional OIDC JWT authenticator (ADR-0030, P10.1b-07). Local keys, injected fetch, no network."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from rag_foundry_api.oidc import (
    JWKS_MAX_BYTES,
    JwksCache,
    JwksFetchError,
    OidcAuthenticator,
    OidcConfigError,
    OidcMapping,
    make_http_fetch,
)
from rag_foundry_core.settings import Settings

pytestmark = pytest.mark.security

ISS = "https://idp.example.test/"
AUD = "rag-foundry"
TENANT = str(uuid.uuid4())
PROJECT = str(uuid.uuid4())
OTHER_PROJECT = str(uuid.uuid4())
NOW = datetime.now(UTC)

_RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_RSA2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_EC = ec.generate_private_key(ec.SECP256R1())


def _jwk(private, kid, algorithm_cls):
    return json.loads(algorithm_cls.to_jwk(private.public_key())) | {"kid": kid, "use": "sig"}


def _jwks(*pairs):
    return {"keys": [_jwk(k, kid, cls) for k, kid, cls in pairs]}


RSA_ALG = jwt.algorithms.RSAAlgorithm
EC_ALG = jwt.algorithms.ECAlgorithm
JWKS = _jwks((_RSA, "rsa1", RSA_ALG), (_EC, "ec1", EC_ALG))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Fetcher:
    def __init__(self, document=None):
        self.document = JWKS if document is None else document
        self.calls = 0
        self.fail = False

    async def __call__(self):
        self.calls += 1
        if self.fail:
            raise JwksFetchError("down")
        return self.document


def claims(**over):
    base = {"iss": ISS, "aud": AUD, "sub": "user-1", "exp": int(time.time()) + 300}
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def sign(payload, key=_RSA, alg="RS256", kid="rsa1"):
    return jwt.encode(payload, key, algorithm=alg, headers={"kid": kid})


def mapping_data(*entries):
    return {"version": 1, "entries": list(entries)}


def entry(match=None, **over):
    base = {
        "match": match or {"sub": "user-1"},
        "actor_id": "alice",
        "tenant_id": TENANT,
        "project_ids": [PROJECT],
        "role": "member",
    }
    base.update(over)
    return base


def make(fetcher=None, clock=None, mapping=None, algorithms=("RS256", "ES256")):
    fetcher = fetcher or Fetcher()
    clock = clock or Clock()
    cache = JwksCache(fetcher, clock)
    mapping = OidcMapping.from_data(mapping or mapping_data(entry()))
    return (
        OidcAuthenticator(issuer=ISS, audience=AUD, algorithms=algorithms, keys=cache, mapping=mapping),
        fetcher,
        clock,
    )


def auth(authenticator, token):
    return asyncio.run(authenticator.authenticate(token, NOW))


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def test_valid_rsa_and_ec_tokens():
    a, _, _ = make()
    ctx = auth(a, sign(claims()))
    assert ctx is not None
    assert (ctx.tenant_id, ctx.project_ids, ctx.actor_id, ctx.mode) == (TENANT, (PROJECT,), "alice", "oidc")
    assert ctx.roles == frozenset({"member"})
    assert auth(a, sign(claims(), key=_EC, alg="ES256", kid="ec1")) is not None


@pytest.mark.parametrize(
    "payload",
    [
        claims(iss="https://evil.example.test/"),
        claims(aud="other"),
        claims(exp=int(time.time()) - 600),
        claims(nbf=int(time.time()) + 600),
        claims(sub=None),
        claims(exp=None),
        claims(iss=None),
        claims(aud=None),
    ],
)
def test_invalid_claims_rejected(payload):
    a, _, _ = make()
    assert auth(a, sign(payload)) is None


def test_small_leeway_allows_slightly_expired():
    a, _, _ = make()
    assert auth(a, sign(claims(exp=int(time.time()) - 30))) is not None


def test_alg_none_rejected():
    a, _, _ = make()
    head = b64(json.dumps({"alg": "none", "kid": "rsa1", "typ": "JWT"}).encode())
    token = f"{head}.{b64(json.dumps(claims()).encode())}."
    assert auth(a, token) is None


def test_hs256_with_public_key_pem_rejected():
    a, _, _ = make()
    pem = _RSA.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    head = b64(json.dumps({"alg": "HS256", "kid": "rsa1", "typ": "JWT"}).encode())
    body = b64(json.dumps(claims()).encode())
    sig = b64(hmac.new(pem, f"{head}.{body}".encode(), hashlib.sha256).digest())
    assert auth(a, f"{head}.{body}.{sig}") is None


def test_wrong_signing_key_and_garbage_rejected():
    a, _, _ = make()
    assert auth(a, sign(claims(), key=_RSA2)) is None
    assert auth(a, "not-a-jwt") is None
    assert auth(a, "a.b.c") is None


def test_configured_hs_algorithm_is_refused_by_settings():
    for bad in ("none", "NONE", "HS256", "hs512"):
        with pytest.raises(ValueError):
            Settings(environment="test", oidc_algorithms=(bad,))


def test_unknown_kid_refreshes_once_per_window():
    a, fetcher, clock = make()
    assert auth(a, sign(claims())) is not None
    assert fetcher.calls == 1
    clock.t += 61
    assert auth(a, sign(claims(), kid="nope")) is None
    assert fetcher.calls == 2
    clock.t += 5
    assert auth(a, sign(claims(), kid="nope2")) is None
    assert fetcher.calls == 2  # within 60 s: no fetch
    clock.t += 61
    assert auth(a, sign(claims(), kid="nope2")) is None
    assert fetcher.calls == 3


def test_rotated_key_found_after_refresh():
    a, fetcher, clock = make()
    assert auth(a, sign(claims())) is not None
    fetcher.document = _jwks((_RSA, "rsa1", RSA_ALG), (_RSA2, "rsa2", RSA_ALG))
    clock.t += 61
    assert auth(a, sign(claims(), key=_RSA2, kid="rsa2")) is not None


def test_stale_window_then_fail_closed():
    a, fetcher, clock = make()
    assert auth(a, sign(claims())) is not None
    fetcher.fail = True
    clock.t += 700  # past ttl, inside 2 * ttl: last good set still used
    assert auth(a, sign(claims())) is not None
    clock.t += 600  # 1300 s since the last good fetch, past 2 * ttl
    assert auth(a, sign(claims())) is None


def test_no_keys_and_failing_fetch_fails_closed():
    fetcher = Fetcher()
    fetcher.fail = True
    a, _, _ = make(fetcher=fetcher)
    assert auth(a, sign(claims())) is None


def test_list_claim_membership_matches():
    m = mapping_data(entry({"claim": "groups", "value": "rag-users"}))
    a, _, _ = make(mapping=m)
    assert auth(a, sign(claims(groups=["x", "rag-users"]))) is not None
    assert auth(a, sign(claims(groups=["x"]))) is None
    assert auth(a, sign(claims(groups="rag-users"))) is not None
    assert auth(a, sign(claims(groups="rag-users-extra"))) is None


def test_two_matching_entries_return_none():
    m = mapping_data(entry(), entry({"claim": "groups", "value": "g"}, actor_id="bob"))
    a, _, _ = make(mapping=m)
    assert auth(a, sign(claims(groups=["g"]))) is None
    assert auth(a, sign(claims(sub="someone-else", groups=["g"]))) is not None


def test_unmapped_sub_returns_none():
    a, _, _ = make()
    assert auth(a, sign(claims(sub="stranger"))) is None


def test_token_claims_cannot_widen_scope():
    a, _, _ = make()
    ctx = auth(
        a, sign(claims(tenant=str(uuid.uuid4()), project=OTHER_PROJECT, project_ids=[OTHER_PROJECT], role="admin"))
    )
    assert ctx is not None
    assert ctx.tenant_id == TENANT and ctx.project_ids == (PROJECT,) and ctx.roles == frozenset({"member"})


@pytest.mark.parametrize(
    "bad",
    [
        {"version": 2, "entries": []},
        {"version": 1, "entries": [], "extra": 1},
        mapping_data(entry(actor_id="local-dev")),
        mapping_data(entry(actor_id="Bad Actor")),
        mapping_data(entry(role="owner")),
        mapping_data(entry(tenant_id="nope")),
        mapping_data(entry(project_ids=[])),
        mapping_data(entry(project_ids=[PROJECT, PROJECT])),
        mapping_data(entry({"claim": "g"})),
        mapping_data(entry({"sub": "x", "claim": "g", "value": "v"})),
        mapping_data({**entry(), "surprise": 1}),
    ],
)
def test_mapping_is_strict(bad):
    with pytest.raises(OidcConfigError):
        OidcMapping.from_data(bad)


def test_settings_all_or_none_and_https_only():
    with pytest.raises(ValueError):
        Settings(environment="test", oidc_issuer=ISS)
    full = {"oidc_issuer": ISS, "oidc_audience": AUD, "oidc_mapping_file": "m.json"}
    for url in ("http://idp.example.test/jwks", "https://u:p@idp.example.test/jwks"):
        with pytest.raises(ValueError):
            Settings(environment="test", oidc_jwks_url=url, **full)
    assert Settings(environment="test", oidc_jwks_url="https://idp.example.test/jwks", **full).oidc_issuer == ISS
    assert Settings(environment="test").oidc_issuer is None


class _CountingStream(httpx.AsyncByteStream):
    def __init__(self, total, chunk):
        self.total, self.chunk, self.sent = total, chunk, 0

    async def __aiter__(self):
        while self.sent < self.total:
            self.sent += self.chunk
            yield b"x" * self.chunk


def test_default_fetch_stops_at_cap_without_buffering_everything():
    stream = _CountingStream(50 * 1024 * 1024, 16 * 1024)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=stream))
    fetch = make_http_fetch("https://idp.example.test/jwks", transport)
    with pytest.raises(JwksFetchError):
        asyncio.run(fetch())
    assert JWKS_MAX_BYTES < stream.sent <= JWKS_MAX_BYTES + 3 * 16 * 1024


def test_default_fetch_ok_no_redirects_and_status_checked():
    body = json.dumps(JWKS).encode()
    ok = make_http_fetch(
        "https://idp.example.test/jwks", httpx.MockTransport(lambda r: httpx.Response(200, content=body))
    )
    assert asyncio.run(ok())["keys"]
    seen = []

    def redirecting(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://evil.example.test/jwks"})

    with pytest.raises(JwksFetchError):
        asyncio.run(make_http_fetch("https://idp.example.test/jwks", httpx.MockTransport(redirecting))())
    assert seen == ["https://idp.example.test/jwks"]
    not_json = make_http_fetch(
        "https://idp.example.test/jwks", httpx.MockTransport(lambda r: httpx.Response(200, content=b"[1]"))
    )
    with pytest.raises(JwksFetchError):
        asyncio.run(not_json())


def test_not_configured_means_no_authenticator_and_no_jwt_import():
    code = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from rag_foundry_api.main import create_app\n"
        "from rag_foundry_core.settings import Settings\n"
        "app = create_app(Settings(environment='test', auth_mode='tokens'))\n"
        "with TestClient(app):\n"
        "    assert app.state.authenticators == ()\n"
        "assert 'jwt' not in sys.modules\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-500:]


def test_key_algorithm_confusion_rejected():
    a, _, _ = make()
    # Header alg ES256 but the kid belongs to the RSA key, and the reverse.
    for alg, kid in (("ES256", "rsa1"), ("RS256", "ec1")):
        head = b64(json.dumps({"alg": alg, "kid": kid, "typ": "JWT"}).encode())
        body = b64(json.dumps(claims()).encode())
        assert auth(a, f"{head}.{body}.{b64(b'x' * 64)}") is None
    good = sign(claims(), key=_EC, alg="ES256", kid="rsa1")  # signed by the EC key, labelled with the RSA kid
    assert auth(a, good) is None


class _SlowStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        for _ in range(1000):
            await asyncio.sleep(0.05)
            yield b" "


def test_default_fetch_has_overall_timeout(monkeypatch):
    import rag_foundry_api.oidc as oidc

    monkeypatch.setattr(oidc, "JWKS_TIMEOUT_S", 0.3)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=_SlowStream()))
    fetch = make_http_fetch("https://idp.example.test/jwks", transport)
    started = time.monotonic()
    with pytest.raises(JwksFetchError):
        asyncio.run(fetch())
    assert time.monotonic() - started < 3
    # A failed fetch leaves the cache failing closed.
    cache = JwksCache(fetch, Clock())
    assert asyncio.run(cache.get_key("rsa1")) is None


def test_key_errors_are_none_not_exceptions():
    class BadKeyCache:
        async def get_key(self, kid):
            return jwt.PyJWK(_jwk(_EC, "rsa1", EC_ALG))  # EC key under an RS256 header: PyJWT raises, never propagates

    a, _, _ = make()
    a._keys = BadKeyCache()
    assert auth(a, sign(claims())) is None
