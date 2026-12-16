import uuid

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.controls import CONTROL_IDS
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

TENANT = str(uuid.uuid4())
PROJECT = str(uuid.uuid4())
OTHER_PROJECT = str(uuid.uuid4())
OTHER_TENANT = str(uuid.uuid4())


class Env:
    def __init__(self, request, uow):
        self.uow = uow
        self.app = create_app(Settings(environment="test"))
        self.app.dependency_overrides[get_uow] = lambda: uow
        self.client = TestClient(self.app)
        self.client.__enter__()
        request.addfinalizer(lambda: self.client.__exit__(None, None, None))

    def as_(self, actor, roles=frozenset(), tenant=TENANT, projects=(PROJECT,)):
        self.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
            tenant_id=tenant, project_ids=projects, actor_id=actor, roles=roles
        )
        return self.client


@pytest.fixture
def env(request):
    return Env(request, InMemoryUnitOfWorkFactory())


ADMIN = frozenset({"admin"})


def _url(cid="", project=PROJECT):
    return f"/api/v1/projects/{project}/controls" + (f"/{cid}" if cid else "")


def _item(body, cid):
    return next(i for i in body["items"] if i["id"] == cid)


def test_get_lists_17_items_in_registry_order_with_defaults(env):
    body = env.as_("member").get(_url()).json()
    assert body["contract_version"] == "1.0" and body["can_admin"] is False
    assert [i["id"] for i in body["items"]] == list(CONTROL_IDS) and len(body["items"]) == 17
    assert _item(body, "paid_models")["value"] is False
    for cid in ("send_file_text_online", "web_fallback", "keep_file_text_in_logs"):
        assert _item(body, cid)["value"] is False
    assert _item(body, "paid_models")["source"] == "default"
    assert _item(env.as_("a", ADMIN).get(_url()).json(), "piece_size")["can_change"] is True
    assert _item(body, "piece_size")["can_change"] is False


def test_member_sets_own_value(env):
    r = env.as_("member").put(_url("creativity"), json={"target": "me", "value": "more"})
    assert r.status_code == 200 and r.json()["reindex_needed"] is False
    item = _item(r.json(), "creativity")
    assert item["value"] == "more" and item["source"] == "user" and item["user_value"] == "more"


def test_member_put_project_is_forbidden(env):
    r = env.as_("member").put(_url("creativity"), json={"target": "project", "value": "more"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    assert "more" not in r.json()["error"]["message"]


def test_locked_control_blocks_member(env):
    r = env.as_("boss", ADMIN).put(_url("paid_models"), json={"target": "project", "value": False, "locked": True})
    assert r.status_code == 200 and _item(r.json(), "paid_models")["locked"] is True
    r = env.as_("member").put(_url("paid_models"), json={"target": "me", "value": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "control_locked"
    assert _item(env.as_("member").get(_url()).json(), "paid_models")["can_change"] is False


@pytest.mark.parametrize(
    ("cid", "value"),
    [("paid_models", 1), ("max_cost_per_question_usd", "0.1234567"), ("creativity", "huge"), ("piece_size", True)],
)
def test_invalid_values_are_422_without_echo(env, cid, value):
    r = env.as_("a", ADMIN).put(_url(cid), json={"target": "me", "value": value})
    assert r.status_code == 422
    assert "huge" not in r.text and "0.1234567" not in r.text


def test_extra_body_key_is_422(env):
    r = env.as_("a", ADMIN).put(_url("paid_models"), json={"target": "me", "value": True, "x": 1})
    assert r.status_code == 422


def test_unknown_control_is_404(env):
    r = env.as_("a", ADMIN).put(_url("nope"), json={"target": "me", "value": True})
    assert r.status_code == 404 and r.json()["error"]["code"] == "unknown_control"
    assert env.as_("a", ADMIN).delete(_url("nope"), params={"target": "me"}).status_code == 404


def test_project_only_control_with_target_me_is_422(env):
    r = env.as_("a", ADMIN).put(_url("max_cost_per_month_usd"), json={"target": "me", "value": "5"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "not_user_overridable"


def test_user_money_above_project_limit_is_422(env):
    r = env.as_("a", ADMIN).put(_url("max_cost_per_question_usd"), json={"target": "me", "value": "5"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "above_project_limit"


def test_admin_piece_size_change_needs_reindex(env):
    c = env.as_("a", ADMIN)
    r = c.put(_url("piece_size"), json={"target": "project", "value": "400"})
    assert r.status_code == 200 and r.json()["reindex_needed"] is True
    assert _item(r.json(), "piece_size")["project_value"] == "400"
    assert _item(r.json(), "piece_size")["runtime_value"] is None
    r = c.put(_url("piece_overlap"), json={"target": "project", "value": "120"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "overlap_too_large"
    r = c.put(_url("piece_size"), json={"target": "project", "value": "200"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "overlap_too_large"


def test_delete_me_returns_to_project_value(env):
    env.as_("boss", ADMIN).put(_url("creativity"), json={"target": "project", "value": "exact"})
    c = env.as_("member")
    c.put(_url("creativity"), json={"target": "me", "value": "more"})
    r = c.delete(_url("creativity"), params={"target": "me"})
    assert r.status_code == 200
    item = _item(r.json(), "creativity")
    assert item["value"] == "exact" and item["source"] == "project" and item["user_value"] is None
    assert c.delete(_url("creativity"), params={"target": "x"}).status_code == 422


def test_delete_project_forbidden_for_member(env):
    r = env.as_("member").delete(_url("creativity"), params={"target": "project"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"


def test_out_of_scope_project_is_404(env):
    c = env.as_("a", ADMIN)
    for call in (
        c.get(_url(project=OTHER_PROJECT)),
        c.put(_url("paid_models", OTHER_PROJECT), json={"target": "me", "value": True}),
        c.delete(_url("paid_models", OTHER_PROJECT), params={"target": "me"}),
    ):
        assert call.status_code == 404


def test_other_tenant_member_never_sees_values_and_users_are_isolated(env):
    env.as_("boss", ADMIN).put(_url("creativity"), json={"target": "project", "value": "exact"})
    env.as_("alice").put(_url("sources_to_read"), json={"target": "me", "value": "8"})
    bob = env.as_("bob").get(_url()).json()
    assert _item(bob, "sources_to_read")["user_value"] is None
    stranger = env.as_("carol", tenant=OTHER_TENANT).get(_url()).json()
    assert _item(stranger, "creativity")["value"] is None and _item(stranger, "creativity")["project_value"] is None
    assert _item(stranger, "sources_to_read")["user_value"] is None


def test_admin_lock_only_write(env):
    r = env.as_("boss", ADMIN).put(_url("paid_models"), json={"target": "project", "locked": True})
    assert r.status_code == 200
    item = _item(r.json(), "paid_models")
    assert item["locked"] is True and item["value"] is False


def test_member_lock_only_write_is_forbidden(env):
    r = env.as_("member").put(_url("paid_models"), json={"target": "project", "locked": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"


def test_write_without_value_for_me_is_422(env):
    r = env.as_("member").put(_url("paid_models"), json={"target": "me"})
    assert r.status_code == 422
