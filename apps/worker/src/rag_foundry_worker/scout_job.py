"""Durable worker handler for one bounded Tech Scout run."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from rag_foundry_domain.credentials import CredentialError
from rag_foundry_jobs.ports import JobContext, JobError
from rag_foundry_providers.budget import RunBudget
from rag_foundry_providers.capabilities import Capability
from rag_foundry_providers.config import load_providers_config
from rag_foundry_providers.keys import KeySource, MappingKeySource
from rag_foundry_providers.ledger import UsageLedger
from rag_foundry_providers.pipeline import build_registry
from rag_foundry_scout.config import ScoutConfig, ScoutConfigError, load_scout_config
from rag_foundry_scout.fetchers import ArxivFetcher, FeedFetcher, GithubFetcher, GuardedClient
from rag_foundry_scout.job import ScoutRunPayload
from rag_foundry_scout.models import ScoutUsage
from rag_foundry_scout.pipeline import run_scout
from rag_foundry_scout.ports import Fetcher, ScoutStoreError
from rag_foundry_storage.sql.scout_store import SqlScoutStore
from rag_foundry_techniques.catalogue import Catalogue


@dataclass(frozen=True)
class ScoutJobRuntime:
    """Per-worker dependencies supplied by the engine integration/runtime factory.

    The factory is called with the job context and returns the database and catalogue
    owned by the worker. Tests may provide a ScoutStore and fetchers directly.
    """

    scout_config_path: Path | None
    providers_config_path: Path | None
    catalogue: Catalogue
    database: Any | None = None
    store: Any | None = None
    fetchers: Sequence[Fetcher] | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    github_token: SecretStr | None = None  # secret; never logged
    key_loader: Callable[[str, tuple[str, ...]], Awaitable[Mapping[str, SecretStr]]] | None = None


FEED_MIN_REQUEST_INTERVAL_SECONDS = 1.0


def _make_fetchers(
    config: ScoutConfig, clock: Callable[[], datetime], github_token: SecretStr | None = None
) -> tuple[Fetcher, ...]:
    hosts = tuple(config.allowed_outbound_domains)

    def client(interval: float) -> GuardedClient:
        return GuardedClient(hosts, interval, clock=clock)

    return (
        ArxivFetcher(client(config.sources.arxiv.min_request_interval_seconds), config.sources.arxiv),
        GithubFetcher(
            client(config.sources.github.min_request_interval_seconds),
            config.sources.github,
            token=github_token,
        ),
        FeedFetcher(client(FEED_MIN_REQUEST_INTERVAL_SECONDS), config.sources.feeds),
    )


def _load_model_selection(
    path: Path | None, config: ScoutConfig, max_usd: Decimal | None = None, keys: KeySource | None = None
) -> tuple[Any | None, RunBudget | None, UsageLedger, str | None]:
    ledger = UsageLedger()
    if config.model_profile is None:
        return None, None, ledger, None
    if path is None:
        raise JobError("scout_providers_config_missing", retryable=False)
    if not path.is_file():
        raise JobError("scout_providers_config_missing", retryable=False)
    try:
        providers = load_providers_config(path)
    except Exception:
        raise JobError("scout_config_invalid", retryable=False) from None
    selected = config.model_profile
    profiles = {profile.id: profile for profile in providers.profiles}
    if selected not in profiles:
        raise JobError("scout_profile_unknown", retryable=False)
    profile = profiles[selected]
    if profile.declared(Capability.STRUCTURED_OUTPUT) is not True:
        raise JobError("scout_model_lacks_structured_output", retryable=False)
    stage_config = providers.model_copy(update={"stages": {**providers.stages, "scout": selected}})
    budget = RunBudget(config.budget.max_usd_per_run if max_usd is None else max_usd)
    try:
        registry = build_registry(stage_config, stages=("scout",), ledger=ledger, budget=budget, keys=keys)
        chat = registry.chat(selected)
    except Exception:
        raise JobError("scout_config_invalid", retryable=False) from None
    return chat, budget, ledger, selected


class ScoutJobHandler:
    payload_model = ScoutRunPayload
    needs_sandbox = None
    timeout_s = 7200  # D3: scout.run is bounded to 2 hours on every engine

    def __init__(self, runtime_factory: Callable[[JobContext], Any]) -> None:
        self._runtime_factory = runtime_factory

    async def run(self, ctx: JobContext, payload: ScoutRunPayload) -> None:
        try:
            runtime = self._runtime_factory(ctx)
            if asyncio.iscoroutine(runtime):
                runtime = await runtime
        except Exception:
            raise self._job_error("scout_store_failed", ctx, False) from None

        if runtime.scout_config_path is None:
            raise JobError("scout_config_invalid", retryable=False)
        try:
            config = load_scout_config(runtime.scout_config_path)
        except (ScoutConfigError, ValueError, OSError):
            raise JobError("scout_config_invalid", retryable=False) from None

        # One run row per scheduled fire: ctx.job_id is stable across attempts, so the USD cap is per fire.
        scout_run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"rag-foundry/scout/{ctx.job_id}"))
        try:
            store = runtime.store if runtime.store is not None else SqlScoutStore(runtime.database)
            status, stored = await store.run_status(ctx.scope, scout_run_id)
            if status == "failed":
                if stored is not None and (stored.usd > 0 or stored.input_tokens > 0 or stored.output_tokens > 0):
                    raise JobError("scout_failed_after_spend", retryable=False)
                # Failed before any model call: rerun the same row for this attempt.
                if not await store.reopen_failed_run(ctx.scope, scout_run_id):
                    raise ScoutStoreError("run_not_reopened")
                status, stored = "running", None
        except JobError:
            raise
        except Exception:
            raise self._job_error("scout_store_failed", ctx, False) from None
        if status == "finished":
            return
        prior = stored if status == "running" and stored is not None else ScoutUsage()
        remaining = max(Decimal("0"), config.budget.max_usd_per_run - prior.usd)
        keys = None
        if runtime.key_loader is not None and config.model_profile is not None:
            if runtime.providers_config_path is None or not runtime.providers_config_path.is_file():
                raise JobError("scout_providers_config_missing", retryable=False)
            try:
                providers = load_providers_config(runtime.providers_config_path)
                profiles = {profile.id: profile for profile in providers.profiles}
                profile = profiles.get(config.model_profile)
                if profile is None:
                    raise JobError("scout_profile_unknown", retryable=False)
                keys = MappingKeySource(await runtime.key_loader(ctx.scope.tenant_id, (profile.provider,)))
            except CredentialError as error:
                if error.code == "credential_unavailable":
                    raise JobError("scout_credential_unavailable", retryable=False) from None
                raise JobError("scout_config_invalid", retryable=False) from None
            except JobError:
                raise
            except Exception:
                raise JobError("scout_config_invalid", retryable=False) from None
        if keys is None:
            chat, budget, ledger, _ = _load_model_selection(runtime.providers_config_path, config, remaining)
        else:
            chat, budget, ledger, _ = _load_model_selection(runtime.providers_config_path, config, remaining, keys)

        try:
            fetchers = (
                tuple(runtime.fetchers)
                if runtime.fetchers is not None
                else _make_fetchers(config, runtime.clock, runtime.github_token)
            )
        except Exception:
            raise self._job_error("scout_store_failed", ctx, False) from None

        last_written = prior.usd
        writer = uuid.uuid4().hex  # tags this attempt's checkpoints

        async def checkpoint(usage: ScoutUsage) -> None:
            nonlocal last_written
            await store.checkpoint_usage(ctx.scope, scout_run_id, usage, replaces=last_written, writer=writer)
            last_written = usage.usd

        cancelled = asyncio.Event()
        if ctx.cancelled.is_set():
            cancelled.set()

        async def watch_cancel() -> None:
            await ctx.cancelled.wait()
            cancelled.set()

        watcher = asyncio.create_task(watch_cancel())
        try:
            await run_scout(
                ctx.scope,
                config,
                fetchers,
                store,
                runtime.catalogue,
                runtime.clock,
                chat=chat,
                budget=budget,
                dry_run=payload.dry_run,
                heartbeat=ctx.heartbeat,
                cancelled=cancelled,
                run_id=scout_run_id,
                resume=status == "running",
                prior=prior,
                spend_checkpoint=checkpoint,
            )
        except asyncio.CancelledError:
            # The engine marks the context before cancelling the handler task.
            if ctx.cancelled.is_set():
                return
            raise
        except ScoutStoreError:
            calls = budget.snapshot().calls if budget is not None else 0
            raise self._job_error("scout_store_failed", ctx, calls > 0) from None
        except JobError:
            raise
        except Exception:
            calls = budget.snapshot().calls if budget is not None else 0
            if ledger.totals().calls > 0:
                calls = max(calls, 1)
            raise self._job_error("scout_run_failed", ctx, calls > 0) from None
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    @staticmethod
    def _job_error(code: str, ctx: JobContext, spent: bool) -> JobError:
        if spent:
            return JobError("scout_failed_after_spend", retryable=False)
        return JobError(code, retryable=ctx.attempt < 2)
