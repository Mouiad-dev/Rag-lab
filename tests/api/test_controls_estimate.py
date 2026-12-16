import uuid
from decimal import Decimal
from types import SimpleNamespace

from _templates import seeded_prompt_store
from fastapi.testclient import TestClient
from rag_foundry_answering.runner import LocalRunner
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_run_service, get_uow
from rag_foundry_api.main import create_app
from rag_foundry_contracts.controls import NextQuestionEstimateView
from rag_foundry_contracts.usage import RunEstimateView
from rag_foundry_core.settings import Settings
from rag_foundry_domain.controls_service import ControlsMonthlyCap
from rag_foundry_domain.indexing import IndexState
from rag_foundry_domain.runtime_settings import RuntimeSettings
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_providers.fake import fake_chat_profile, fake_embedding_profile

TENANT = str(uuid.uuid4())
PROJECT = str(uuid.uuid4())
VERSION_ID = str(uuid.uuid4())
BASE = f"/api/v1/projects/{PROJECT}"
ESTIMATE = f"{BASE}/controls/estimate"
ADMIN = frozenset({"admin"})


class CountingModel:
    def __init__(self, profile):
        self.profile, self.calls = profile, 0

    async def complete(self, request):
        self.calls += 1
        raise AssertionError("no model call expected")

    async def embed(self, texts, *, input_type="document"):
        self.calls += 1
        raise AssertionError("no model call expected")


class Index:
    def __init__(self):
        self.version = SimpleNamespace(id=VERSION_ID, state=IndexState.READY)

    async def get_index_version(self, scope, index_version_id):
        return self.version

    async def max_chunk_chars(self, scope, index_version_id):
        return 300


def _paid(profile):
    caps = profile.capabilities.model_copy(update={"local": False})
    return profile.model_copy(
        update={"capabilities": caps, "cost_per_mtok_in": Decimal(1), "cost_per_mtok_out": Decimal(2)}
    )


class Env:
    def __init__(self, *, paid=False):
        chat = CountingModel(_paid(fake_chat_profile()) if paid else fake_chat_profile())
        embed = CountingModel(fake_embedding_profile())
        self.models = (chat, embed)
        self.uow = InMemoryUnitOfWorkFactory(indexes=Index(), prompts=seeded_prompt_store())
        self.runner = LocalRunner(
            self.uow,
            None,
            model_factory=lambda *_a: (chat, embed),
            base=RuntimeSettings(),
            cap_source=ControlsMonthlyCap(self.uow),
        )
        self.app = create_app(Settings(environment="test"))
        self.app.dependency_overrides[get_uow] = lambda: self.uow
        self.app.dependency_overrides[get_run_service] = lambda: self.runner
        self.client = TestClient(self.app)

    def as_(self, actor, roles=frozenset(), projects=(PROJECT,)):
        self.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
            tenant_id=TENANT, project_ids=projects, actor_id=actor, roles=roles
        )
        return self.client

    def put(self, cid, value, target="project"):
        r = self.as_("boss", ADMIN).put(f"{BASE}/controls/{cid}", json={"target": target, "value": value})
        assert r.status_code == 200, r.text

    def calls(self):
        return [m.calls for m in self.models]


def test_local_runner_estimate_is_zero_and_stays_on_this_computer():
    env = Env()
    r = env.as_("member").get(ESTIMATE)
    assert r.status_code == 200
    data = r.json()
    NextQuestionEstimateView.model_validate(data)
    assert data["data_location"] == "this_computer"
    assert data["estimate"]["total_max_usd"] == "0" and data["estimate"]["blocked_reason"] is None
    assert env.calls() == [0, 0]


def test_paid_runner_defaults_are_blocked_because_paid_calls_are_off():
    env = Env(paid=True)
    data = env.as_("member").get(ESTIMATE).json()
    assert data["estimate"]["blocked_reason"] == "paid_calls_off"
    assert data["data_location"] == "this_computer"
    assert env.calls() == [0, 0]


def test_stored_monthly_cap_is_enforced_on_estimate_and_runs_and_can_be_raised():
    env = Env(paid=True)
    env.put("paid_models", True)
    env.put("send_file_text_online", True)
    env.put("max_cost_per_question_usd", "10")
    env.put("max_cost_per_month_usd", "0.000001")
    data = env.as_("member").get(ESTIMATE).json()
    assert data["estimate"]["blocked_reason"] == "monthly_cap_reached"
    assert data["data_location"] == "online"
    assert isinstance(data["estimate"]["total_max_usd"], str)
    run = env.as_("member").post(f"{BASE}/runs", json={"question": "Q", "technique_id": "R01"})
    assert run.status_code == 409 and run.json()["error"]["code"] == "monthly_cap_reached"
    assert env.calls() == [0, 0]
    env.put("max_cost_per_month_usd", "100")
    again = env.as_("member").get(ESTIMATE).json()
    assert again["estimate"]["blocked_reason"] is None
    assert env.uow.run_usage._rows == {}


def test_member_value_changes_the_estimate_for_that_member_only():
    env = Env(paid=True)
    env.put("paid_models", True)
    env.put("send_file_text_online", True)
    env.put("max_cost_per_question_usd", "10")
    url = f"{ESTIMATE}?index_version_id={VERSION_ID}"

    def total(actor):
        return Decimal(env.as_(actor).get(url).json()["estimate"]["total_max_usd"])

    env.put("sources_to_read", "3")
    low = total("alice")
    r = env.as_("alice").put(f"{BASE}/controls/sources_to_read", json={"target": "me", "value": "8"})
    assert r.status_code == 200
    assert total("alice") > low
    assert total("bob") == low


def test_estimate_for_project_out_of_scope_is_404_and_writes_nothing():
    env = Env()
    r = env.as_("member").get(f"/api/v1/projects/{uuid.uuid4()}/controls/estimate")
    assert r.status_code == 404
    env.as_("member").get(ESTIMATE)
    assert env.uow.run_usage._rows == {} and env.uow.committed == 0


def test_usage_contract_1_0_payload_still_validates():
    old = {
        "contract_version": "1.0",
        "steps": [],
        "total_max_usd": "0",
        "paid_steps": 0,
        "monthly_cap_usd": None,
        "blocked_by_cap": False,
    }
    view = RunEstimateView.model_validate(old)
    assert view.blocked_reason is None and view.question_cap_usd is None
