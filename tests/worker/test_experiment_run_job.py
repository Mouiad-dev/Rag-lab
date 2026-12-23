import asyncio
import hashlib
import json
import types
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.testing import make_scope
from rag_foundry_evaluation import EvalCase, EvalDataset, EvalDocument
from rag_foundry_evaluation.dataset import dump_dataset
from rag_foundry_evaluation.runner import run_id
from rag_foundry_jobs.experiment_run import ExperimentRunJobPayload
from rag_foundry_jobs.ports import JobError
from rag_foundry_techniques.catalogue import load_catalogue
from rag_foundry_techniques.catalogue_path import resolve_catalogue_path
from rag_foundry_techniques.registry import TechniqueRegistry
from rag_foundry_worker import experiment_run_job as worker_job
from rag_foundry_worker.experiment_run_job import ExperimentRunJobHandler, ExperimentRunRuntime

TEXT = "A locally stored document about retrieval."


def _dataset(text=TEXT, *, dataset_id="tiny", version="1.0"):
    return EvalDataset(
        format="rag-foundry.eval-dataset",
        format_version="1",
        dataset_id=dataset_id,
        dataset_version=version,
        description="small offline dataset",
        documents=(
            EvalDocument(doc_key="doc1", text_sha256=hashlib.sha256(text.encode()).hexdigest(), length=len(text)),
        ),
        cases=(
            EvalCase(
                case_id="case1",
                question="What is this document about?",
                language="en",
                split="dev",
                answerable=False,
                relevant=(),
            ),
        ),
    )


@dataclass
class _Version:
    id: str = "index-v1"
    extraction_view_ids: tuple = ("view-1",)
    embedding_profile_id: str = "local-embed"


class _Embedder:
    class _Profile:
        id = "local-embed"

        class _Capabilities:
            local = True

        capabilities = _Capabilities()

    profile = _Profile()

    def __init__(self):
        self.calls = []

    async def embed(self, texts, **_kwargs):
        self.calls.extend(texts)
        return [[0.0] for _ in texts]


class _Registry:
    class _Plugin:
        class _Manifest:
            version = "1"

        manifest = _Manifest()

    def validate_config(self, _technique_id, config):
        return _Config(**config)

    def plugin(self, _technique_id):
        return self._Plugin()


class _Config(BaseModel):
    k: int


class _Experiments:
    def __init__(self):
        self.rows = {}

    async def record(self, scope, new, _now):
        key = (scope.tenant_id, scope.project_id, new.run_id)
        self.rows.setdefault(key, new)
        return self.rows[key]


class _Index:
    def __init__(self):
        self.version = _Version()

    async def get_index_version(self, _scope, version_id):
        if version_id != "index-v1":
            raise NotFoundError
        return self.version

    async def list_chunks(self, *_args, **_kwargs):
        return []


class _Uow:
    def __init__(self, experiments, index):
        self.experiments = experiments
        self.indexes = index

    async def commit(self):
        pass


class _UowFactory:
    def __init__(self, experiments, index):
        self.experiments = experiments
        self.index = index

    @asynccontextmanager
    async def __call__(self, **_kwargs):
        yield _Uow(self.experiments, self.index)


class _SourceReader:
    text = TEXT

    def __init__(self, *_args):
        pass

    async def view_source(self, _scope, view_id):
        return types.SimpleNamespace(text=self.text, extraction_view_id=view_id)


class _Ctx:
    def __init__(self, scope):
        self.scope = scope


SENTINEL = "sentinel-fingerprint"


def _setup(monkeypatch, tmp_path, *, text=TEXT, dataset=None, local=True, run_error=None):
    scope = make_scope()
    data = dataset or _dataset()
    folder = Path(tmp_path) / scope.tenant_id / scope.project_id
    folder.mkdir(parents=True)
    (folder / f"{data.dataset_id}.json").write_text(dump_dataset(data), encoding="utf-8")
    monkeypatch.setattr(worker_job, "PayloadSourceReader", _SourceReader)
    _SourceReader.text = text
    experiments = _Experiments()
    embedder = _Embedder()
    embedder.profile.capabilities.local = local
    index = _Index()
    runtime = ExperimentRunRuntime(
        uow=_UowFactory(experiments, index),
        object_store=object(),
        embedder=embedder,
        registry=_Registry(),
        test_sets_dir=Path(tmp_path),
    )

    async def runtime_factory(_ctx):
        return runtime

    async def fingerprint(*_args):
        return SENTINEL

    monkeypatch.setattr(worker_job, "index_fingerprint", fingerprint)
    configs = []

    async def run(dataset, config, **_kwargs):
        configs.append(config)
        rid = run_id(config)
        body = {
            "format": "rag-foundry.eval-run-results",
            "format_version": "1",
            "run_id": rid,
            "config": config.model_dump(mode="json"),
        }
        if run_error:
            body["cases"] = [{"case_id": "case1", "status": "error", "error": run_error}]
        return types.SimpleNamespace(run_id=rid, results_json=json.dumps(body, sort_keys=True))

    monkeypatch.setattr(worker_job, "run_experiment", run)
    payload = ExperimentRunJobPayload(
        dataset_id=data.dataset_id,
        dataset_version=data.dataset_version,
        dataset_sha256=worker_job.dataset_sha256(data),
        index_version_id="index-v1",
        technique_id="R03",
        technique_config={"k": 3},
        requested_by="offline-test",
    )
    handler = ExperimentRunJobHandler(runtime_factory)
    handler.configs = configs
    handler.index = index
    return scope, data, experiments, payload, handler


def test_records_once_and_duplicate_run_is_success(monkeypatch, tmp_path):
    async def run():
        scope, _data, experiments, payload, handler = _setup(monkeypatch, tmp_path)
        ctx = _Ctx(scope)
        await handler.run(ctx, payload)
        await handler.run(ctx, payload)
        assert len(experiments.rows) == 1
        row = next(iter(experiments.rows.values()))
        assert row.run_id.startswith("run-")
        assert row.techniques[0].technique_id == "R03"
        assert row.recorded_by == "offline-test"
        assert handler.configs[0].index_fingerprint == SENTINEL

    asyncio.run(run())


def test_non_local_embedder_is_rejected_before_embedding(monkeypatch, tmp_path):
    async def run():
        scope, _data, experiments, payload, handler = _setup(monkeypatch, tmp_path, local=False)
        embedder = (await handler._runtime_factory(_Ctx(scope))).embedder
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == "non_local_model"
        assert embedder.calls == []
        assert not experiments.rows

    asyncio.run(run())


def test_embedding_profile_mismatch_is_rejected(monkeypatch, tmp_path):
    async def run():
        scope, _data, experiments, payload, handler = _setup(monkeypatch, tmp_path)
        handler.index.version = _Version(embedding_profile_id="remote-embed")
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == "non_local_model"
        assert not experiments.rows

    asyncio.run(run())


def test_index_version_not_found_is_binding_failed(monkeypatch, tmp_path):
    async def run():
        scope, _data, _experiments, payload, handler = _setup(monkeypatch, tmp_path)
        payload = payload.model_copy(update={"index_version_id": "missing"})
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == "binding_failed"

    asyncio.run(run())


def test_provider_error_case_is_retryable(monkeypatch, tmp_path):
    async def run():
        scope, _data, experiments, payload, handler = _setup(
            monkeypatch, tmp_path, run_error="ProviderUnavailableError:provider_unavailable"
        )
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == "provider_unavailable"
        assert info.value.retryable is True
        assert not experiments.rows

    asyncio.run(run())


def test_dataset_version_mismatch_is_not_found(monkeypatch, tmp_path):
    async def run():
        scope, _data, _experiments, payload, handler = _setup(monkeypatch, tmp_path)
        payload = payload.model_copy(update={"dataset_version": "9.9"})
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == "test_set_not_found"

    asyncio.run(run())


def test_payload_contract_and_idempotency_key():
    from rag_foundry_jobs.experiment_run import (
        EXPERIMENT_RUN_JOB_TYPE,
        experiment_run_idempotency_key,
    )

    assert EXPERIMENT_RUN_JOB_TYPE == "experiment.run"
    key = experiment_run_idempotency_key("a" * 64, "idx", "R02", "admin", 0)
    assert key.startswith(f"experiment:{'a' * 64}:idx:R02:") and key.endswith(":0")
    assert key == experiment_run_idempotency_key("a" * 64, "idx", "R02", "admin", 0)
    assert key != experiment_run_idempotency_key("a" * 64, "idx", "R02", "admin", 1)
    assert key != experiment_run_idempotency_key("a" * 64, "idx", "R02", "other", 0)
    # jobs.idempotency_key is varchar(200); index ids are UUIDs
    assert len(experiment_run_idempotency_key("a" * 64, "i" * 36, "R02", "\u0645" * 128, 10**6)) <= 200
    with pytest.raises(ValidationError):
        ExperimentRunJobPayload(
            dataset_id="d",
            dataset_version="1",
            dataset_sha256="bad",
            index_version_id="i",
            technique_id="R02",
            technique_config={},
            requested_by="tester",
        )


def test_binding_text_mismatch_fails(monkeypatch, tmp_path):
    async def run():
        scope, _data, _experiments, payload, handler = _setup(monkeypatch, tmp_path, text="edited document")
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == "binding_failed"

    asyncio.run(run())


def test_unregistered_technique_has_its_own_code(monkeypatch, tmp_path):
    async def run():
        scope, _data, experiments, payload, handler = _setup(monkeypatch, tmp_path)
        runtime = await handler._runtime_factory(_Ctx(scope))
        empty = TechniqueRegistry(load_catalogue(resolve_catalogue_path(None)))

        async def runtime_factory(_ctx):
            return replace(runtime, registry=empty)

        handler._runtime_factory = runtime_factory
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == str(info.value) == "technique_unavailable"
        assert info.value.retryable is False
        assert not experiments.rows

    asyncio.run(run())


def test_changed_test_set_fails(monkeypatch, tmp_path):
    async def run():
        scope, _data, _experiments, payload, handler = _setup(
            monkeypatch, tmp_path, dataset=_dataset("changed dataset")
        )
        payload = payload.model_copy(update={"dataset_sha256": "0" * 64})
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == "test_set_changed"

    asyncio.run(run())


def test_results_over_limit_fails(monkeypatch, tmp_path):
    async def run():
        scope, _data, _experiments, payload, handler = _setup(monkeypatch, tmp_path)
        monkeypatch.setattr("rag_foundry_domain.experiments.RESULTS_MAX_BYTES", 1)
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(scope), payload)
        assert info.value.code == "experiment_failed"

    asyncio.run(run())


def test_project_dataset_is_not_visible_from_another_scope(monkeypatch, tmp_path):
    async def run():
        scope, _data, _experiments, payload, handler = _setup(monkeypatch, tmp_path)
        other = make_scope()
        with pytest.raises(JobError) as info:
            await handler.run(_Ctx(other), payload)
        assert info.value.code == "test_set_not_found"

    asyncio.run(run())
