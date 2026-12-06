"""Auth core (ADR-0030 D1, D4, D7): bearer parsing, 401 codes and headers, no credential leaks."""

from __future__ import annotations

import logging
import secrets

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import Auth, AuthContext, DevAuthenticator, parse_bearer
from rag_foundry_api.auth_rate_limit import FailedAuthLimiter
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain import LOCAL_DEV_SCOPE

URL = "/api/v1/catalogue"


class _Fake:
    def __init__(self, accept: str | None):
        self.accept = accept

    async def authenticate(self, credential, now):
        if self.accept is not None and secrets.compare_digest(credential, self.accept):
            return AuthContext(tenant_id="t", project_ids=("p",), actor_id="a")
        return None


def _app(mode="tokens", **kwargs):
    app = create_app(Settings(environment="test", auth_mode=mode, **kwargs))
    app.state.auth_limiter = FailedAuthLimiter(ip_limit=10_000, prefix_limit=10_000)
    return app


def _probe_app(mode="tokens", accept=None, authenticators=True):
    app = _app(mode)
    app.state.authenticators = (_Fake(accept),) if authenticators else ()

    @app.get("/_probe")
    async def _probe(auth: Auth) -> dict[str, str]:
        return {"actor": auth.actor_id, "mode": auth.mode}

    return app


def _token() -> str:
    return "ragf_" + secrets.token_hex(4) + "_" + secrets.token_urlsafe(32)


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
def test_parse_bearer_accepts_scheme_case_insensitively(scheme):
    assert parse_bearer(f"{scheme} abc") == "abc"


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Bearer a b",
        "Bearer  a",
        "Basic abc",
        "Bearer a,b",
        "Bearer a\tb",
        "Bearer a\x00",
        "Bearer " + "a" * 9000,
        "abc",
    ],
)
def test_parse_bearer_rejects(header):
    with pytest.raises(ValueError):
        parse_bearer(header)


def test_parse_bearer_error_has_no_value():
    hidden = "".join(["sek", "ret"]) + "x" * 5
    with pytest.raises(ValueError) as info:
        parse_bearer(f"Basic {hidden}")
    assert hidden not in str(info.value)


def test_not_configured_when_no_authenticators():
    c = TestClient(_probe_app(authenticators=False))
    r = c.get("/_probe", headers={"Authorization": "Bearer x"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth_not_configured"
    assert r.headers["www-authenticate"] == "Bearer"


def test_required_and_invalid_codes_all_carry_www_authenticate(caplog):
    good = _token()
    wrong = _token()
    c = TestClient(_probe_app(accept=good))
    caplog.set_level(logging.DEBUG)
    r = c.get("/_probe")
    assert (r.status_code, r.json()["error"]["code"]) == (401, "auth_required")
    assert r.headers["www-authenticate"] == "Bearer"
    for header in (f"Bearer {wrong}", f"Basic {wrong}", f"Bearer {wrong} extra", "", f"Bearer {wrong}," + wrong):
        r = c.get("/_probe", headers={"Authorization": header})
        assert (r.status_code, r.json()["error"]["code"]) == (401, "auth_invalid"), header
        assert r.headers["www-authenticate"] == "Bearer"
        assert wrong not in r.text
    r = c.get("/_probe", headers={"Authorization": "Bearer " + "a" * 9000})
    assert r.json()["error"]["code"] == "auth_invalid"
    assert wrong not in caplog.text and good not in caplog.text


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
def test_valid_credential_passes(scheme):
    good = _token()
    c = TestClient(_probe_app(accept=good))
    r = c.get("/_probe", headers={"Authorization": f"{scheme} {good}"})
    assert r.status_code == 200 and r.json() == {"actor": "a", "mode": "token"}


def test_dev_mode_needs_no_header():
    c = TestClient(_probe_app(mode="dev", authenticators=False))
    r = c.get("/_probe")
    assert r.status_code == 200 and r.json() == {"actor": "local-dev", "mode": "dev"}


@pytest.mark.anyio
async def test_dev_authenticator_context():
    from datetime import UTC, datetime

    ctx = await DevAuthenticator().authenticate("x", datetime.now(UTC))
    assert ctx is not None
    assert (ctx.actor_id, ctx.mode, ctx.roles) == ("local-dev", "dev", frozenset({"admin"}))
    assert ctx.scopes()[0].tenant_id == LOCAL_DEV_SCOPE.tenant_id


def test_prod_with_dev_mode_raises_without_values():
    canary = "".join(["CANARY", "X", "91"])
    with pytest.raises(ValueError) as info:
        Settings(environment="prod", auth_mode="dev", database_url="postgresql+psycopg://u:" + canary + "@h/db")
    assert "dev" in str(info.value)  # message names the rule only
    assert canary not in str(info.value)
    Settings(environment="prod", auth_mode="tokens")


def test_non_loopback_dev_warns_once_without_values(caplog):
    caplog.set_level(logging.WARNING)
    create_app(Settings(environment="test", auth_mode="dev", api_host="0.0.0.0"))
    assert [r.getMessage() for r in caplog.records if "dev_mode" in r.getMessage()] == [
        "auth dev_mode non_loopback_host"
    ]
    caplog.clear()
    create_app(Settings(environment="test", auth_mode="dev"))
    assert not [r for r in caplog.records if "dev_mode" in r.getMessage()]
