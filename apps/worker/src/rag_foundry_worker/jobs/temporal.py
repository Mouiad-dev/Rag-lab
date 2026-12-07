"""Temporal adapter for the engine-neutral job contract.

Temporal is optional. Nothing outside this module imports its SDK, and the SDK
is imported here only when an engine is constructed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.models import JobRecord, JobSpec, JobStatus
from rag_foundry_jobs.ports import JobContext, JobEngine, JobError, ScopeGuard
from rag_foundry_jobs.registry import JobRegistry, handler_timeout_s, run_handler
from rag_foundry_sandbox import sandbox_run
from rag_foundry_sandbox.errors import SandboxError
from rag_foundry_sandbox.ports import Sandbox, SandboxHandle

from rag_foundry_worker.jobs.cron import next_after

_LOG = logging.getLogger(__name__)
_TEMPORAL_ERROR: ModuleNotFoundError | None = None
try:
    from temporalio import activity
    from temporalio.api.enums.v1 import PendingActivityState
    from temporalio.client import (
        Client,
        Schedule,
        ScheduleActionStartWorkflow,
        ScheduleAlreadyRunningError,
        ScheduleOverlapPolicy,
        SchedulePolicy,
        ScheduleSpec,
        ScheduleUpdate,
        WorkflowFailureError,
        WorkflowHistoryEventFilterType,
    )
    from temporalio.common import (
        RetryPolicy as TemporalRetryPolicy,
    )
    from temporalio.common import (
        WorkflowIDConflictPolicy,
        WorkflowIDReusePolicy,
    )
    from temporalio.exceptions import ApplicationError, WorkflowAlreadyStartedError
    from temporalio.service import RPCError, RPCStatusCode
    from temporalio.worker import Worker

    from rag_foundry_worker.jobs.temporal_workflow import RagJobWorkflow
except ModuleNotFoundError as exc:  # pragma: no cover - exercised without the optional extra
    # Only a missing temporalio package means "extra not installed"; any other import error
    # (a wrong name after an SDK change) must fail loudly instead of silently skipping tests.
    if exc.name != "temporalio":
        raise
    _TEMPORAL_ERROR = exc
    _SCHEDULE_ALREADY_RUNNING_ERRORS: tuple[type[BaseException], ...] = ()
else:
    _SCHEDULE_ALREADY_RUNNING_ERRORS = (ScheduleAlreadyRunningError,)


def _require_temporal() -> None:
    if _TEMPORAL_ERROR is not None:
        raise JobError("engine_unavailable", retryable=False) from None


# Termination reason that marks "cancelled before any activity started" (no worker had to see it).
_CANCEL_REASON = "rag-job-cancelled-before-start"
# Heartbeats carry cancellation to the activity; throttle them to 1 s so cancel lands quickly.
_HEARTBEAT_THROTTLE = timedelta(seconds=1)


def workflow_id_for(scope: Scope, idempotency_key: str) -> str:
    """Return a stable workflow ID without putting tenant/project IDs in it."""
    scope_digest = hashlib.sha256(f"{scope.tenant_id}:{scope.project_id}".encode()).hexdigest()[:32]
    key_digest = hashlib.sha256(idempotency_key.encode()).hexdigest()
    return f"rag-job-{scope_digest}-{key_digest}"


def _status(value: Any) -> JobStatus:
    name = getattr(value, "name", str(value)).upper()
    if "COMPLETED" in name:
        return JobStatus.SUCCEEDED
    if "FAILED" in name or "TIMED_OUT" in name or "TERMINATED" in name:
        return JobStatus.FAILED
    if "CANCEL" in name:
        return JobStatus.CANCELLED
    return JobStatus.RUNNING


async def _action_job_type(description: Any) -> str | None:
    """The `job_type` in a described schedule's action request; None when it cannot be read."""
    args = list(description.schedule.action.args)
    if args and not isinstance(args[0], dict):  # a described action carries raw payloads
        try:
            args = await description.data_converter.decode(args)
        except Exception:
            return None
    request = args[0] if args else None
    return request.get("job_type") if isinstance(request, dict) else None


@dataclass
class _ScheduleState:
    schedule_id: str
    scope: Scope
    cron: str
    next_fire_at: datetime
    enabled: bool = True


@dataclass
class _Context(JobContext):
    job_id: str
    run_id: str
    attempt: int
    scope: Scope
    cancelled: asyncio.Event
    sandbox: SandboxHandle | None = None

    async def heartbeat(self) -> None:
        _require_temporal()
        activity.heartbeat(self.attempt)


if _TEMPORAL_ERROR is not None:  # Keeps importing the adapter possible without the optional SDK.

    class RagJobWorkflow:  # pragma: no cover - fallback only
        pass


class TemporalJobEngine(JobEngine):
    """Execute registered job handlers as Temporal workflows and activities."""

    capabilities = frozenset({"handler_timeout"})

    def __init__(
        self,
        client: Any,
        registry: JobRegistry,
        guard: ScopeGuard,
        clock,
        *,
        task_queue: str = "rag-foundry-jobs",
        lease_timeout_s: float = 30,
        sandbox: Sandbox | None = None,
        store: Any | None = None,
    ) -> None:
        _require_temporal()
        if not task_queue or lease_timeout_s <= 0:
            raise ValueError("invalid Temporal worker configuration")
        self.client = client
        self.registry = registry
        self.guard = guard
        self.clock = clock
        self.task_queue = task_queue
        self.lease_timeout_s = lease_timeout_s
        self.sandbox = sandbox
        self.store = store if store is not None else {"schedules": {}, "records": {}}
        self._schedule_states: dict[str, _ScheduleState] = self.store.setdefault("schedules", {})
        self._records: dict[str, dict[str, Any]] = self.store.setdefault("records", {})
        self.scheduler = _TemporalScheduler(self)
        # Jobs whose activity is running in this process, and jobs whose activity ended recently (job id ->
        # monotonic end time, pruned after drain_timeout_s). run_worker drains both before it stops.
        self._inflight: set[str] = set()
        self._ended: dict[str, float] = {}
        self.drain_timeout_s = 10.0
        self.cancel_timeout_s = 10.0

    async def enqueue(self, spec: JobSpec) -> JobRecord:
        self.registry.validate_payload(spec.job_type, spec.payload)
        workflow_id = workflow_id_for(spec.scope, spec.idempotency_key)
        existing = self._records.get(workflow_id)
        if existing is not None:
            if existing["job_type"] != spec.job_type or existing["payload"] != spec.payload:
                raise JobError("idempotency_conflict", retryable=False)
            return await self.get(workflow_id, spec.scope)
        request = {
            "job_id": workflow_id,
            "run_id": workflow_id,
            "job_type": spec.job_type,
            "payload": spec.payload,
            "scope": {"tenant_id": spec.scope.tenant_id, "project_id": spec.scope.project_id},
            "retry": spec.retry.model_dump(),
            "heartbeat_timeout_s": self.lease_timeout_s,
        }
        timeout_s = handler_timeout_s(self.registry.get(spec.job_type))
        if timeout_s is not None:
            request["timeout_s"] = timeout_s
        memo = {
            "job_id": workflow_id,
            "scope": request["scope"],
            "job_type": spec.job_type,
            "created_at": self.clock(),
            "run_at": spec.run_at,
            "payload_hash": hashlib.sha256(
                json.dumps(spec.payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
            ).hexdigest(),
        }
        delay = max(timedelta(0), spec.run_at - self.clock())
        try:
            handle = await self.client.start_workflow(
                RagJobWorkflow.run,
                request,
                id=workflow_id,
                task_queue=self.task_queue,
                id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                retry_policy=None,
                memo=memo,
                start_delay=delay,
            )
        except WorkflowAlreadyStartedError:
            handle = self.client.get_workflow_handle(workflow_id)
        except Exception:
            raise JobError("job_store_unavailable") from None
        try:
            description = await handle.describe()
            persisted = await self._decode_memo(description)
        except Exception:
            raise JobError("job_store_unavailable") from None
        if persisted.get("scope") != request["scope"]:
            raise JobError("job_not_found", retryable=False)
        payload_hash = hashlib.sha256(
            json.dumps(spec.payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        ).hexdigest()
        if persisted.get("job_type") != spec.job_type or persisted.get("payload_hash") != payload_hash:
            raise JobError("idempotency_conflict", retryable=False)
        self._records[workflow_id] = {
            "scope": spec.scope,
            "job_type": spec.job_type,
            "payload": spec.payload,
            "created_at": self.clock(),
            "run_at": spec.run_at,
            "retry": spec.retry,
        }
        return await self._record_from_handle(workflow_id, spec.scope, handle)

    async def _decode_memo(self, description: Any) -> dict[str, Any]:
        memo = description.raw_info.memo.fields if description.raw_info.memo else {}
        if not memo:
            return {}
        decoded = await self.client.data_converter.decode(list(memo.values()))
        return dict(zip(memo.keys(), decoded, strict=True))

    async def get(self, job_id: str, scope: Scope) -> JobRecord:
        handle = self.client.get_workflow_handle(job_id)
        return await self._record_from_handle(job_id, scope, handle)

    async def _record_from_handle(self, job_id: str, scope: Scope, handle: Any) -> JobRecord:
        try:
            description = await handle.describe()
        except Exception:
            raise JobError("job_not_found", retryable=False) from None
        metadata = self._records.get(job_id)
        stored_scope = metadata.get("scope") if metadata else None
        if stored_scope != scope:
            # Read the persisted memo when an engine instance was recreated.
            try:
                values = await self._decode_memo(description)
                stored_scope = Scope.model_validate(values.get("scope"))
            except Exception:
                raise JobError("job_not_found", retryable=False) from None
            if stored_scope != scope:
                raise JobError("job_not_found", retryable=False)
        status = _status(description.status)
        cancelled_before_start = False
        if "TERMINATED" in getattr(description.status, "name", str(description.status)).upper():
            by_cancel, activity_started = await _terminated_as_cancel(handle)
            if by_cancel:
                status = JobStatus.CANCELLED
                # attempt 0 only when history shows no activity start (see cancel() for the race window).
                cancelled_before_start = not activity_started
        raw_info = getattr(description, "raw_info", None)
        # start_time is always decoded as a datetime, including before a
        # delayed workflow has produced its first history event.
        not_started = getattr(raw_info, "history_length", 1) == 0
        if not_started and status is JobStatus.RUNNING:
            status = JobStatus.QUEUED
        if metadata is None:
            try:
                values = await self._decode_memo(description)
            except Exception:
                values = {}
        else:
            values = {}
        created = metadata.get("created_at") if metadata else values.get("created_at", description.start_time)
        run_at = metadata.get("run_at") if metadata else values.get("run_at", description.start_time or created)
        raw_description = getattr(description, "raw_description", None)
        pending = getattr(raw_description, "pending_activities", ()) if raw_description is not None else ()
        default_attempt = 0 if status in (JobStatus.QUEUED, JobStatus.RUNNING) or cancelled_before_start else 1
        attempt = max((getattr(item, "attempt", 0) for item in pending), default=default_attempt)
        if not pending and status in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED):
            # A closed workflow has no pending activity; the history keeps the final attempt number.
            attempt = max(attempt, await _last_activity_attempt(handle))
        failure = next(
            (last_failure for item in pending if (last_failure := getattr(item, "last_failure", None))), None
        )
        if status is JobStatus.FAILED:
            try:
                await handle.result()
            except WorkflowFailureError as exc:
                failure = exc.cause
            except Exception:
                pass
        last_error_code = _failure_type(failure)
        return JobRecord(
            job_id=job_id,
            run_id=description.run_id,
            status=status,
            attempt=attempt,
            scope=scope,
            last_error_code=last_error_code,
            created_at=created,
            updated_at=description.close_time or description.start_time or created,
            run_at=run_at,
            heartbeat_at=None,
            engine_ref_ids={"workflow_id": description.id, "workflow_run_id": description.run_id},
        )

    async def cancel(self, job_id: str, scope: Scope) -> JobRecord:
        # Scope is checked before making a mutating Temporal call.
        record = await self.get(job_id, scope)
        if record.status in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED):
            return record
        handle = self.client.get_workflow_handle(job_id)
        try:
            description = await handle.describe()
            pending = getattr(getattr(description, "raw_description", None), "pending_activities", ())
            if _never_started(pending):
                # No activity has started (none scheduled, or only a first attempt waiting for a worker), so no
                # handler or sandbox exists and a cancel request would wait for a worker. Terminate now with a
                # fixed reason that reads back as CANCELLED. Known window: an activity may start between
                # describe and terminate; it then stops on its next heartbeat (about 1 s; sandbox_run cleans
                # up) and the record reports attempt 1 when the history shows the start.
                await handle.terminate(reason=_CANCEL_REASON)
                return await self.get(job_id, scope)
            await handle.cancel()
        except JobError:
            raise
        except Exception:
            # The workflow may have closed between describe and terminate/cancel: report what it is now.
            return await self.get(job_id, scope)
        # Cancellation reaches the activity on its next heartbeat; wait (bounded) for the workflow to close.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.cancel_timeout_s
        record = await self.get(job_id, scope)
        while record.status in (JobStatus.QUEUED, JobStatus.RUNNING) and loop.time() < deadline:
            await asyncio.sleep(0.05)
            record = await self.get(job_id, scope)
        return record

    async def add_schedule(self, scope: Scope, *, job_type: str, cron: str, payload: dict) -> dict:
        # The schedule id is (scope, job type): a changed cron, payload or `timeout_s` updates the one schedule in
        # place and keeps its pause state. Older ids that hashed the cron are deleted by `_delete_legacy_schedules`.
        try:
            first_fire = next_after(cron, self.clock())
        except ValueError:
            raise JobError("cron_invalid", retryable=False) from None
        self.registry.validate_payload(job_type, payload)
        schedule_material = f"{scope.tenant_id}:{scope.project_id}:{job_type}"
        schedule_digest = hashlib.sha256(schedule_material.encode()).hexdigest()
        schedule_id = f"rag-schedule-{schedule_digest}"
        schedule_spec = JobSpec(
            job_type=job_type,
            scope=scope,
            payload=payload,
            idempotency_key=schedule_id,
            run_at=first_fire,
        )
        action_request = {
            "job_id": schedule_id,
            "run_id": schedule_id,
            "job_type": job_type,
            "payload": payload,
            "scope": {"tenant_id": scope.tenant_id, "project_id": scope.project_id},
            "retry": schedule_spec.retry.model_dump(),
            "heartbeat_timeout_s": self.lease_timeout_s,
        }
        timeout_s = handler_timeout_s(self.registry.get(job_type))
        if timeout_s is not None:
            action_request["timeout_s"] = timeout_s

        def build_action() -> Any:
            return ScheduleActionStartWorkflow(
                RagJobWorkflow.run,
                action_request,
                id=schedule_id,
                task_queue=self.task_queue,
                memo={"job_id": schedule_id, "scope": action_request["scope"]},
                retry_policy=None,  # the activity alone owns retries, as for direct jobs (ADR-0005 note)
            )

        result = {"schedule_id": schedule_id, "scope": scope, "cron": cron, "job_type": job_type, "payload": payload}
        try:
            await self.client.create_schedule(
                schedule_id,
                Schedule(
                    action=build_action(),
                    spec=ScheduleSpec(cron_expressions=[cron]),
                    policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
                ),
                memo={"scope": action_request["scope"]},
            )
        except _SCHEDULE_ALREADY_RUNNING_ERRORS:
            try:
                await self.client.get_schedule_handle(schedule_id).update(
                    lambda update_input: self._updated_schedule(update_input, build_action(), cron)
                )
            except Exception:
                raise JobError("job_store_unavailable") from None
        except Exception:
            raise JobError("job_store_unavailable") from None
        await self._delete_legacy_schedules(scope, job_type, schedule_id)
        state = self._schedule_states.get(schedule_id)
        if state is None:
            self._schedule_states[schedule_id] = _ScheduleState(schedule_id, scope, cron, first_fire)
        else:
            state.cron, state.next_fire_at = cron, first_fire
        return result

    @staticmethod
    def _updated_schedule(update_input: Any, action: Any, cron: str) -> Any:
        schedule = update_input.description.schedule
        schedule.action = action
        schedule.spec = ScheduleSpec(cron_expressions=[cron])
        return ScheduleUpdate(schedule=schedule)  # schedule.state (pause) is kept as described

    async def _delete_legacy_schedules(self, scope: Scope, job_type: str, stable_id: str) -> None:
        """Delete older `rag-schedule-*` ids of the same scope and job type (they hashed the cron)."""
        scope_memo = {"tenant_id": scope.tenant_id, "project_id": scope.project_id}
        try:
            async for entry in await self.client.list_schedules():
                if not entry.id.startswith("rag-schedule-") or entry.id == stable_id:
                    continue
                if (await entry.memo()).get("scope") != scope_memo:
                    continue
                handle = self.client.get_schedule_handle(entry.id)
                description = await handle.describe()
                if await _action_job_type(description) != job_type:
                    continue
                try:
                    await handle.delete()
                except RPCError as exc:
                    if exc.status != RPCStatusCode.NOT_FOUND:
                        raise
                _LOG.info("legacy_schedule_deleted schedule_id=%s", entry.id)
                self._schedule_states.pop(entry.id, None)
        except Exception:
            _LOG.warning("legacy_schedule_cleanup_failed code=job_store_unavailable")
            raise JobError("job_store_unavailable") from None

    async def disable_schedule(self, schedule_id: str, scope: Scope) -> None:
        state = self._schedule_states.get(schedule_id)
        if state is None or state.scope != scope or not state.enabled:
            raise JobError("schedule_not_found", retryable=False)
        try:
            await self.client.get_schedule_handle(schedule_id).pause(note="disabled by job engine")
        except Exception:
            raise JobError("schedule_not_found", retryable=False) from None
        state.enabled = False

    async def run_worker(self, stop: asyncio.Event) -> None:
        worker = Worker(
            self.client,
            task_queue=self.task_queue,
            workflows=[RagJobWorkflow],
            activities=[self._run_activity],
            max_heartbeat_throttle_interval=_HEARTBEAT_THROTTLE,
            default_heartbeat_throttle_interval=_HEARTBEAT_THROTTLE,
        )
        async with worker:
            await stop.wait()
            await self._drain()

    async def _drain(self) -> None:
        """Keep the worker polling until activities here have ended and their workflows have closed.

        The activity result still needs one workflow task to complete the workflow. Stopping the
        worker right after the handler returns would leave the job RUNNING with nobody to close it.
        Bounded by `drain_timeout_s`; anything still open is picked up by the next worker. Only closed
        entries are removed, so concurrent run_worker calls on one engine never drop each other's jobs.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.drain_timeout_s
        while True:
            waiting = set(self._inflight)
            for job_id in list(self._ended):
                if job_id in waiting:
                    continue
                try:
                    description = await self.client.get_workflow_handle(job_id).describe()
                except Exception:
                    self._ended.pop(job_id, None)
                    continue
                if _status(description.status) is JobStatus.RUNNING:
                    waiting.add(job_id)
                else:
                    self._ended.pop(job_id, None)
            if not waiting or loop.time() >= deadline:
                return
            await asyncio.sleep(0.1)

    def _activity_ended(self, job_id: str) -> None:
        self._inflight.discard(job_id)
        now = asyncio.get_running_loop().time()
        for old, ended_at in list(self._ended.items()):
            if now - ended_at > self.drain_timeout_s:
                del self._ended[old]  # long ended: closed, or the next worker's job; keeps the map bounded
        self._ended[job_id] = now

    async def recover(self) -> int:
        # Temporal owns activity leases and retries; retries reap the preceding sandbox.
        return 0

    async def _run_activity(self, request: dict[str, Any]) -> None:
        info = activity.info()
        scope = Scope.model_validate(request["scope"])
        # A scheduled fire runs as workflow "<schedule id>-<scheduled time>": that id is unique per fire.
        job_id = info.workflow_id or request["job_id"]
        temporal_run = info.workflow_run_id or request["run_id"]
        attempt = info.attempt
        run_id = temporal_run
        context = _Context(job_id, run_id, attempt, scope, asyncio.Event())
        self._inflight.add(job_id)  # before the handler runs: it may set the worker's stop event
        try:
            if attempt > 1 and self.sandbox is not None:
                try:
                    await self.sandbox.reap_run(f"{run_id}:{attempt - 1}", scope)
                except Exception:
                    raise JobError("reap_failed", retryable=True) from None
            await self.guard.check(scope)
            handler = self.registry.get(request["job_type"])
            payload = handler.payload_model.model_validate(request["payload"])

            timeout_s = request.get("timeout_s")

            async def invoke() -> None:
                sandbox_spec = getattr(handler, "needs_sandbox", None)
                if sandbox_spec is None:
                    await run_handler(handler, context, payload, timeout_s)
                    return
                if self.sandbox is None:
                    raise JobError("sandbox_not_configured", retryable=False)
                async with sandbox_run(self.sandbox, f"{run_id}:{attempt}", scope, sandbox_spec) as handle:
                    context.sandbox = handle
                    await run_handler(handler, context, payload, timeout_s)

            child = asyncio.create_task(invoke())
            # Heartbeat for the handler: keeps the lease alive and is how Temporal delivers cancellation.
            beat = asyncio.create_task(_heartbeat_until_done(child, attempt))
            try:
                await asyncio.shield(child)
            except asyncio.CancelledError:
                context.cancelled.set()
                child.cancel()
                await asyncio.gather(child, return_exceptions=True)
                raise
            finally:
                beat.cancel()
                await asyncio.gather(beat, return_exceptions=True)
        except asyncio.CancelledError:
            context.cancelled.set()
            raise
        except JobError as exc:
            raise ApplicationError(exc.code, type=exc.code, non_retryable=not exc.retryable) from None
        except SandboxError:
            raise ApplicationError("job_handler_error", type="job_handler_error") from None
        except Exception:
            raise ApplicationError("job_handler_error", type="job_handler_error") from None
        finally:
            self._activity_ended(job_id)

    if _TEMPORAL_ERROR is None:
        _run_activity = activity.defn(name="rag_job_activity")(_run_activity)


class _TemporalScheduler:
    def __init__(self, engine: TemporalJobEngine) -> None:
        self.engine = engine

    async def tick(self, now: datetime | None = None) -> int:
        """No-op: Temporal owns schedule timing and dispatch."""
        return 0


async def create_temporal_engine(
    registry: JobRegistry,
    guard: ScopeGuard,
    clock,
    store: Any | None = None,
    *,
    client: Any | None = None,
    address: str | None = None,
    task_queue: str = "rag-foundry-jobs",
    lease_timeout_s: float = 30,
    sandbox: Sandbox | None = None,
) -> TemporalJobEngine:
    """Factory that connects only when called, using the configured endpoint."""
    _require_temporal()
    if client is None:
        endpoint = address
        if endpoint is None:
            import os

            endpoint = os.environ.get("RAG_TEMPORAL_ADDRESS")
        if not endpoint:
            raise JobError("engine_unavailable", retryable=False)
        try:
            client = await Client.connect(endpoint)
        except Exception:
            raise JobError("engine_unavailable", retryable=False) from None
    return TemporalJobEngine(
        client,
        registry,
        guard,
        clock,
        task_queue=task_queue,
        lease_timeout_s=lease_timeout_s,
        sandbox=sandbox,
        store=store,
    )


def temporal_retry_policy(policy):
    """Map the engine-neutral retry policy to the SDK's activity policy."""
    _require_temporal()
    return TemporalRetryPolicy(
        initial_interval=timedelta(seconds=policy.backoff_s),
        backoff_coefficient=policy.backoff_factor,
        maximum_interval=timedelta(seconds=policy.max_backoff_s),
        maximum_attempts=policy.max_attempts,
    )


async def _heartbeat_until_done(child: asyncio.Task, attempt: int) -> None:
    while not child.done():
        activity.heartbeat(attempt)
        await asyncio.sleep(_HEARTBEAT_THROTTLE.total_seconds() / 2)


def _never_started(pending: Any) -> bool:
    """True when no pending activity has started: none, or only a first attempt still SCHEDULED."""
    return all(
        getattr(item, "state", None) == PendingActivityState.PENDING_ACTIVITY_STATE_SCHEDULED
        and getattr(item, "attempt", 1) <= 1
        for item in pending
    )


async def _terminated_as_cancel(handle: Any) -> tuple[bool, bool]:
    """(terminated by `cancel`, an activity start is in the history) for a terminated workflow."""
    try:
        history = await handle.fetch_history(event_filter_type=WorkflowHistoryEventFilterType.ALL_EVENT)
    except Exception:
        return False, False
    by_cancel = started = False
    for event in history.events:
        if event.HasField("activity_task_started_event_attributes"):
            started = True
        if event.HasField("workflow_execution_terminated_event_attributes"):
            by_cancel = event.workflow_execution_terminated_event_attributes.reason == _CANCEL_REASON
    return by_cancel, started


async def _last_activity_attempt(handle: Any) -> int:
    """Highest attempt on an ActivityTaskStarted event in the history (0 when unreadable or none).

    This runs in the client, not in workflow code; reading history (instead of changing the workflow result)
    keeps the workflow definition unchanged, so running and old workflows stay readable.
    Source: temporalio.api.history.v1.ActivityTaskStartedEventAttributes.attempt (SDK 1.37.0).
    """
    try:
        history = await handle.fetch_history(event_filter_type=WorkflowHistoryEventFilterType.ALL_EVENT)
    except Exception:
        return 0
    return max(
        (
            event.activity_task_started_event_attributes.attempt
            for event in history.events
            if event.HasField("activity_task_started_event_attributes")
        ),
        default=0,
    )


def _timeout_code(timeout_type: Any) -> str:
    # temporalio.exceptions.TimeoutType (1.37.0): START_TO_CLOSE=1, SCHEDULE_TO_START=2, SCHEDULE_TO_CLOSE=3,
    # HEARTBEAT=4. The proto enum temporalio.api.enums.v1.TimeoutType uses the same numbers.
    try:
        value = int(timeout_type)
    except (TypeError, ValueError):
        return "job_handler_error"
    if value in (1, 3):
        return "job_timeout"
    if value == 4:
        return "job_lease_lost"
    return "job_handler_error"


def _failure_type(failure: Any) -> str | None:
    """Always a str or None. Timeout failures map to registered job error codes."""
    if failure is None:
        return None
    error_type = getattr(failure, "type", None)
    if isinstance(error_type, str):
        if error_type:
            return error_type
    elif error_type is not None:
        return _timeout_code(error_type)
    has_field = getattr(failure, "HasField", None)
    if callable(has_field) and has_field("timeout_failure_info"):
        return _timeout_code(failure.timeout_failure_info.timeout_type)
    if callable(has_field):
        application = failure.application_failure_info if has_field("application_failure_info") else None
    else:
        application = getattr(failure, "application_failure_info", None)
    code = getattr(application, "type", None) if application is not None else None
    if code:
        return code
    if callable(has_field):
        cause = failure.cause if has_field("cause") else None
    else:
        cause = getattr(failure, "cause", None)
    return _failure_type(cause) if cause is not None else None
