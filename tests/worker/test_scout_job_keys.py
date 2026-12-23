import asyncio
import json
import os
from pathlib import Path

import pytest
from pydantic import SecretStr
from rag_foundry_domain.credentials import CredentialError
from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.ports import JobError
from rag_foundry_providers.capabilities import Capabilities
from rag_foundry_providers.config import Endpoint, ProvidersConfig
from rag_foundry_providers.fake import fake_chat_profile
from rag_foundry_scout.memory import InMemoryScoutStore
from rag_foundry_techniques.catalogue import Catalogue
from rag_foundry_worker import scout_job
from rag_foundry_worker.scout_job import ScoutJobHandler, ScoutJobRuntime, ScoutRunPayload

SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)
TENANT_B = "5a3b2c1d-4e6f-4789-8abc-123456789abc"


class Context:
    job_id = "key-test"
    attempt = 1
    scope = SCOPE

    def __init__(self):
        self.cancelled = asyncio.Event()

    async def heartbeat(self):
        pass


def _files(tmp_path: Path):
    example = Path(__file__).resolve().parents[2] / "config" / "scout.example.json"
    scout_config = json.loads(example.read_text(encoding="utf-8"))
    scout_config["model_profile"] = "selected"
    scout_path = tmp_path / "scout.json"
    scout_path.write_text(json.dumps(scout_config), encoding="utf-8")
    profile = fake_chat_profile("selected").model_copy(
        update={"capabilities": Capabilities(streaming=True, tool_calling=False, structured_output=True, local=False)}
    )
    providers = ProvidersConfig(
        schema_version=1,
        endpoints=(
            Endpoint(
                id="fake",
                adapter="anthropic",
                api_key_env="SCOUT_TEST_KEY",
                local=False,
            ),
        ),
        profiles=(profile,),
        stages={"scout": "selected"},
    )
    providers_path = tmp_path / "providers.json"
    providers_path.write_text(providers.model_dump_json(), encoding="utf-8")
    return scout_path, providers_path


def _runtime(scout_path, providers_path, loader=None):
    return ScoutJobRuntime(
        scout_config_path=scout_path,
        providers_config_path=providers_path,
        catalogue=Catalogue(schema_version=2, entries=(), allowed_plugin_kinds=()),
        store=InMemoryScoutStore(),
        key_loader=loader,
    )


def _capture_keys(monkeypatch):
    seen = []

    class Registry:
        def chat(self, profile):
            return object()

    def build(config, **kwargs):
        source = kwargs["keys"]
        stored = source.key_for("fake") if source is not None else None
        seen.append(stored.get_secret_value() if stored else os.environ.get("SCOUT_TEST_KEY"))
        return Registry()

    monkeypatch.setattr(scout_job, "build_registry", build)

    async def no_scout(*args, **kwargs):
        return None

    monkeypatch.setattr(scout_job, "run_scout", no_scout)
    return seen


def test_stored_key_is_used_for_tenant_a_and_never_tenant_b(monkeypatch, tmp_path):
    scout_path, providers_path = _files(tmp_path)
    seen = _capture_keys(monkeypatch)

    async def loader(tenant, endpoints):
        assert endpoints == ("fake",)
        return {"fake": SecretStr("stored-tenant-a")} if tenant == SCOPE.tenant_id else {}

    async def run():
        os.environ["SCOUT_TEST_KEY"] = "environment-value"
        try:
            await ScoutJobHandler(lambda _: _runtime(scout_path, providers_path, loader)).run(
                Context(), ScoutRunPayload(dry_run=True)
            )
            other = Context()
            other.scope = Scope(tenant_id=TENANT_B, project_id=SCOPE.project_id)
            await ScoutJobHandler(lambda _: _runtime(scout_path, providers_path, loader)).run(
                other, ScoutRunPayload(dry_run=True)
            )
        finally:
            os.environ.pop("SCOUT_TEST_KEY", None)

    asyncio.run(run())
    assert seen == ["stored-tenant-a", "environment-value"]


def test_empty_loader_uses_environment_path_and_no_loader_is_unchanged(monkeypatch, tmp_path):
    scout_path, providers_path = _files(tmp_path)
    seen = _capture_keys(monkeypatch)
    monkeypatch.setenv("SCOUT_TEST_KEY", "environment-value")

    async def empty_loader(tenant, endpoints):
        return {}

    async def run():
        for loader in (empty_loader, None):
            await ScoutJobHandler(lambda _, key_loader=loader: _runtime(scout_path, providers_path, key_loader)).run(
                Context(), ScoutRunPayload(dry_run=True)
            )

    asyncio.run(run())
    assert seen == ["environment-value", "environment-value"]
    assert os.environ["SCOUT_TEST_KEY"] == "environment-value"


def test_unavailable_stored_key_fails_without_building_registry(monkeypatch, tmp_path):
    scout_path, providers_path = _files(tmp_path)
    monkeypatch.setenv("SCOUT_TEST_KEY", "environment-value")

    async def unavailable(tenant, endpoints):
        raise CredentialError("credential_unavailable", "fake")

    def no_build(*args, **kwargs):
        pytest.fail("registry build would permit env fallback")

    monkeypatch.setattr(scout_job, "build_registry", no_build)

    async def run():
        with pytest.raises(JobError) as error:
            await ScoutJobHandler(lambda _: _runtime(scout_path, providers_path, unavailable)).run(
                Context(), ScoutRunPayload(dry_run=True)
            )
        assert error.value.code == "scout_credential_unavailable"
        assert error.value.retryable is False

    asyncio.run(run())
    assert os.environ["SCOUT_TEST_KEY"] == "environment-value"
