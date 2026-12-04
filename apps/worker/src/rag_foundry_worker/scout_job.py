"""Durable worker handler for one bounded Tech Scout run."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, StrictBool
from rag_foundry_providers.budget import RunBudget
from rag_foundry_providers.capabilities import Capability
from rag_foundry_providers.config import load_providers_config
from rag_foundry_providers.ledger import UsageLedger
from rag_foundry_providers.pipeline import build_registry
from rag_foundry_scout.config import ScoutConfig, ScoutConfigError, load_scout_config
from rag_foundry_scout.fetchers import ArxivFetcher, FeedFetcher, GithubFetcher, GuardedClient
from rag_foundry_scout.pipeline import run_scout
from rag_foundry_scout.ports import Fetcher, ScoutStoreError
from rag_foundry_storage.sql.scout_store import SqlScoutStore
from rag_foundry_techniques.catalogue import Catalogue

from rag_foundry_worker.jobs.ports import JobContext, JobError


class ScoutRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    dry_run: StrictBool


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


FEED_MIN_REQUEST_INTERVAL_SECONDS = 1.0


def _make_fetchers(config: ScoutConfig, clock: Callable[[], datetime]) -> tuple[Fetcher, ...]:
    hosts = tuple(config.allowed_outbound_domains)

    def client(interval: float) -> GuardedClient:
        return GuardedClient(hosts, interval, clock=clock)

    return (
        ArxivFetcher(client(config.sources.arxiv.min_request_interval_seconds), config.sources.arxiv),
        GithubFetcher(client(config.sources.github.min_request_interval_seconds), config.sources.github),
        FeedFetcher(client(FEED_MIN_REQUEST_INTERVAL_SECONDS), config.sources.feeds),
    )


def _load_model_selection(
    path: Path | None, config: ScoutConfig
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
    budget = RunBudget(config.budget.max_usd_per_run)
    try:
        registry = build_registry(stage_config, stages=("scout",), ledger=ledger, budget=budget)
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
        chat, budget, ledger, _ = _load_model_selection(runtime.providers_config_path, config)

        try:
            store = runtime.store if runtime.store is not None else SqlScoutStore(runtime.database)
            fetchers = (
                tuple(runtime.fetchers) if runtime.fetchers is not None else _make_fetchers(config, runtime.clock)
            )
        except Exception:
            raise self._job_error("scout_store_failed", ctx, False) from None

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
