"""Durable worker handler for frozen experiment runs."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from rag_foundry_domain import NotFoundError
from rag_foundry_domain.errors import ExperimentError
from rag_foundry_domain.uow import UnitOfWorkFactory
from rag_foundry_evaluation import (
    BoundDocument,
    EvaluationError,
    build_run_config,
    check_answers,
    check_binding,
    index_fingerprint,
    run_experiment,
)
from rag_foundry_evaluation.dataset import dataset_sha256
from rag_foundry_evaluation.records import summarize_results
from rag_foundry_evaluation.runner import TechniqueSpec, git_code_version
from rag_foundry_evaluation.test_sets import TestSetStore
from rag_foundry_indexing.context_expansion import PayloadSourceReader
from rag_foundry_jobs.experiment_run import ExperimentRunJobPayload
from rag_foundry_jobs.ports import JobContext, JobError
from rag_foundry_providers.errors import ProviderError
from rag_foundry_techniques.errors import TechniqueError

from rag_foundry_worker.experiment_answers import ANSWER_TECHNIQUE_ID, AnswerRuntime, is_outage, make_ask
from rag_foundry_worker.experiment_retrievers import make_experiment_retriever_factory

logger = logging.getLogger("rag_foundry_worker")


def _subclass_names(cls: type) -> frozenset[str]:
    names = {cls.__name__}
    for sub in cls.__subclasses__():
        names |= _subclass_names(sub)
    return frozenset(names)


# The runner records type(exc).__name__ per failed case; any ProviderError subclass means an outage/limit.
_PROVIDER_ERROR_NAMES = _subclass_names(ProviderError)


@dataclass(frozen=True)
class ExperimentRunRuntime:
    uow: UnitOfWorkFactory
    object_store: object
    embedder: object
    registry: object
    test_sets_dir: Path | None
    repo_root: Path | None = None
    answers: AnswerRuntime | None = None  # None: the test checks search only


class ExperimentRunJobHandler:
    payload_model = ExperimentRunJobPayload
    timeout_s = 1800
    needs_sandbox = None

    def __init__(self, runtime_factory: Callable[[JobContext], Awaitable[ExperimentRunRuntime]]) -> None:
        self._runtime_factory = runtime_factory

    async def run(self, ctx: JobContext, payload: ExperimentRunJobPayload) -> None:
        started_at = time.monotonic()
        try:
            runtime = await self._runtime_factory(ctx)
            try:
                dataset = TestSetStore(runtime.test_sets_dir).get(ctx.scope, payload.dataset_id)
            except KeyError:
                raise JobError("test_set_not_found", retryable=False) from None
            if dataset.dataset_version != payload.dataset_version:
                raise JobError("test_set_not_found", retryable=False)
            if dataset_sha256(dataset) != payload.dataset_sha256:
                raise JobError("test_set_changed", retryable=False)

            async with runtime.uow(read_only=True) as read_uow:
                try:
                    version = await read_uow.indexes.get_index_version(ctx.scope, payload.index_version_id)
                except NotFoundError:
                    raise JobError("binding_failed", retryable=False) from None
            if runtime.embedder.profile.capabilities.local is not True:
                raise JobError("non_local_model", retryable=False)
            if version.embedding_profile_id != runtime.embedder.profile.id:
                raise JobError("non_local_model", retryable=False)

            source = PayloadSourceReader(runtime.object_store, runtime.uow)
            binding, sources = {}, {}
            try:
                for document in dataset.documents:
                    for view_id in version.extraction_view_ids:
                        view = await source.view_source(ctx.scope, view_id)
                        if (
                            hashlib.sha256(view.text.encode("utf-8")).hexdigest() == document.text_sha256
                            and len(view.text) == document.length
                        ):
                            binding[document.doc_key] = BoundDocument(extraction_view_id=view_id, text=view.text)
                            sources[view_id] = view
                            break
                if len(binding) != len(dataset.documents):
                    raise JobError("binding_failed", retryable=False)
                check_binding(dataset, binding)
            except EvaluationError:
                raise JobError("binding_failed", retryable=False) from None

            async with runtime.uow(read_only=True) as read_uow:
                index = read_uow.indexes
                try:
                    fingerprint = await index_fingerprint(ctx.scope, index, version, binding)
                except EvaluationError as exc:
                    if exc.code != "binding_unbound_view":
                        raise
                    # The index holds text the test set does not know, so it has no judgment for it: a hit there
                    # would count as wrong even when it is right. Stop before any question is embedded.
                    raise JobError("test_set_incomplete", retryable=False) from None
                repo_root = runtime.repo_root
                if repo_root is None:
                    candidate = Path.cwd()
                    repo_root = candidate if (candidate / ".git").exists() else None
                code_version = (
                    git_code_version(repo_root)
                    if repo_root is not None
                    else "pkg-" + importlib.metadata.version("rag-foundry-worker")
                )
                config = build_run_config(
                    dataset,
                    registry=runtime.registry,
                    techniques=(
                        TechniqueSpec(
                            label=payload.technique_id,
                            technique_id=payload.technique_id,
                            config=payload.technique_config,
                        ),
                    ),
                    index_fingerprint=fingerprint,
                    splits=("dev", "validation"),
                    allow_held_out=False,
                    code_version=code_version,
                )
                output = await run_experiment(
                    dataset,
                    config,
                    binding=binding,
                    registry=runtime.registry,
                    factory=make_experiment_retriever_factory(
                        scope=ctx.scope, index=index, version=version, embedder=runtime.embedder
                    ),
                    scope=ctx.scope,
                    index=index,
                    version=version,
                )
            results = json.loads(output.results_json)
            if any(
                row.get("status") == "error" and str(row.get("error", "")).split(":", 1)[0] in _PROVIDER_ERROR_NAMES
                for row in results.get("cases", [])
            ):
                raise JobError("provider_unavailable", retryable=True)
            results_json = output.results_json
            if runtime.answers is not None:
                # Outside every unit of work: these are the slow model calls.
                checks = await check_answers(
                    dataset,
                    splits=config.splits,
                    technique_id=ANSWER_TECHNIQUE_ID,
                    answer_model=runtime.answers.runner.model_profiles()[0].model,
                    ask=make_ask(
                        runtime.answers,
                        scope=ctx.scope,
                        index_version_id=version.id,
                        actor=payload.requested_by,
                        sources=sources,
                        view_to_doc={bound.extraction_view_id: key for key, bound in binding.items()},
                    ),
                    judge=runtime.answers.judge,
                    judge_chat=runtime.answers.judge_chat,
                    is_outage=is_outage,
                    time_limit_s=runtime.answers.time_limit_s,
                    hard_limit_s=runtime.answers.hard_limit_s,
                    started_at=started_at,
                )
                results["answers"] = checks.model_dump(mode="json")
                results_json = json.dumps(results, ensure_ascii=True, sort_keys=True, indent=2) + "\n"
            record = summarize_results(results_json, recorded_by=payload.requested_by)
            async with runtime.uow() as uow:
                await uow.experiments.record(ctx.scope, record, datetime.now(UTC))
                await uow.commit()
        except JobError:
            raise
        except ProviderError:
            raise JobError("provider_unavailable", retryable=True) from None
        except TechniqueError:
            raise JobError("technique_unavailable", retryable=False) from None
        except (EvaluationError, ExperimentError):
            raise JobError("experiment_failed", retryable=False) from None
        logger.info(
            "experiment_run_done dataset_id=%s dataset_version=%s index_version_id=%s technique_id=%s",
            payload.dataset_id,
            payload.dataset_version,
            payload.index_version_id,
            payload.technique_id,
        )
