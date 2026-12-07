from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from enum import Enum
from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.models import JobSpec, RetryPolicy
from rag_foundry_jobs.ports import JobError
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_worker.jobs import temporal

SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)


class _AsyncItems:
    def __init__(self, items):
        self.items = list(items)

    def __aiter__(self):
        async def gen():
            for item in self.items:
                yield item

        return gen()


def test_workflow_id_hashes_tenant_and_project() -> None:
    result = temporal.workflow_id_for(SCOPE, "once")
    same = temporal.workflow_id_for(SCOPE, "once")
    assert result.startswith("rag-job-")
    assert SCOPE.tenant_id not in result and SCOPE.project_id not in result
    assert SCOPE.tenant_id.replace("-", "") not in result
    assert SCOPE.project_id.replace("-", "") not in result
    assert result == same
    assert result != temporal.workflow_id_for(
        Scope(tenant_id="8f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id=SCOPE.project_id), "once"
    )
    assert result != temporal.workflow_id_for(
        Scope(tenant_id=SCOPE.tenant_id, project_id="8a7b6c5d-4e3f-4a2b-9c1d-0e1f2a3b4c5d"), "once"
    )


def test_retry_policy_mapping() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    mapped = temporal.temporal_retry_policy(
        RetryPolicy(max_attempts=4, backoff_s=2, backoff_factor=3, max_backoff_s=20)
    )
    assert mapped.maximum_attempts == 4
    assert mapped.initial_interval.total_seconds() == 2
    assert mapped.backoff_coefficient == 3
    assert mapped.maximum_interval.total_seconds() == 20


def test_cancel_checks_scope_before_temporal_cancel() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")

    class Client:
        def get_workflow_handle(self, workflow_id):
            raise AssertionError("scope mismatch must stop before Temporal handle lookup")

    async def denied(job_id, scope):
        raise JobError("job_not_found", retryable=False)

    engine = temporal.TemporalJobEngine(Client(), JobRegistry(), object(), lambda: datetime.now(UTC))
    engine.get = denied
    with pytest.raises(JobError, match="job_not_found"):
        asyncio.run(engine.cancel("job-id", SCOPE))


def test_activity_reaps_previous_attempt_and_maps_reap_failure_retryably(monkeypatch) -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")

    class Payload(BaseModel):
        value: int

    class Guard:
        async def check(self, scope):
            return None

    class Sandbox:
        async def reap_run(self, run_id, scope):
            assert run_id == "temporal-run:2"
            raise RuntimeError("backend details are suppressed")

    class Client:
        pass

    registry = JobRegistry()

    class Handler:
        payload_model = Payload
        needs_sandbox = None

        async def run(self, ctx, payload):
            raise AssertionError("reap failure must prevent handler execution")

    registry.register("test", Handler())
    engine = temporal.TemporalJobEngine(Client(), registry, Guard(), lambda: datetime.now(UTC), sandbox=Sandbox())
    monkeypatch.setattr(
        temporal.activity,
        "info",
        lambda: type("Info", (), {"workflow_id": "wf", "workflow_run_id": "temporal-run", "attempt": 3})(),
    )
    request = {
        "job_id": "job-id",
        "run_id": "logical-run",
        "job_type": "test",
        "payload": {"value": 1},
        "scope": {"tenant_id": SCOPE.tenant_id, "project_id": SCOPE.project_id},
    }

    with pytest.raises(temporal.ApplicationError) as exc:
        asyncio.run(engine._run_activity(request))
    assert exc.value.type == "reap_failed"
    assert exc.value.non_retryable is False


def test_context_heartbeat_calls_temporal_activity_heartbeat(monkeypatch) -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    calls = []
    monkeypatch.setattr(temporal.activity, "heartbeat", lambda *details: calls.append(details))
    context = temporal._Context("job", "run", 2, SCOPE, asyncio.Event())
    asyncio.run(context.heartbeat())
    assert calls == [(2,)]


def test_missing_optional_extra_has_explicit_unavailable_error(monkeypatch) -> None:
    monkeypatch.setattr(temporal, "_TEMPORAL_ERROR", ModuleNotFoundError(name="temporalio"))
    with pytest.raises(JobError, match="engine_unavailable"):
        temporal._require_temporal()


def test_start_workflow_policies_and_existing_scope_mismatch(monkeypatch) -> None:
    class ConflictPolicy(Enum):
        USE_EXISTING = "use_existing"

    class ReusePolicy(Enum):
        REJECT_DUPLICATE = "reject_duplicate"

    class AlreadyStartedError(Exception):
        pass

    class Workflow:
        @staticmethod
        async def run(request):
            return None

    monkeypatch.setattr(temporal, "_TEMPORAL_ERROR", None)
    monkeypatch.setattr(temporal, "WorkflowIDConflictPolicy", ConflictPolicy, raising=False)
    monkeypatch.setattr(temporal, "WorkflowIDReusePolicy", ReusePolicy, raising=False)
    monkeypatch.setattr(temporal, "WorkflowAlreadyStartedError", AlreadyStartedError, raising=False)
    monkeypatch.setattr(temporal, "RagJobWorkflow", Workflow)

    class Payload(BaseModel):
        value: int

    class Handler:
        payload_model = Payload

        async def run(self, ctx, payload):
            return None

    class Handle:
        async def describe(self):
            memo = type("Memo", (), {"fields": {"scope": object()}})()
            return type("Description", (), {"raw_info": type("Raw", (), {"memo": memo})()})()

    class Converter:
        async def decode(self, values):
            return [{"tenant_id": "different-tenant", "project_id": "different-project"}]

    class Client:
        data_converter = Converter()

        async def start_workflow(self, workflow, request, **kwargs):
            self.kwargs = kwargs
            self.request = request
            return Handle()

    registry = JobRegistry()
    registry.register("test", Handler())
    client = Client()
    engine = temporal.TemporalJobEngine(client, registry, object(), lambda: datetime.now(UTC), lease_timeout_s=17)
    spec = JobSpec(
        job_type="test",
        scope=SCOPE,
        payload={"value": 1},
        idempotency_key="existing",
        run_at=datetime.now(UTC),
    )
    with pytest.raises(JobError, match="job_not_found"):
        asyncio.run(engine.enqueue(spec))
    assert client.kwargs["id_conflict_policy"] is ConflictPolicy.USE_EXISTING
    assert client.kwargs["id_reuse_policy"] is ReusePolicy.REJECT_DUPLICATE
    assert client.kwargs["retry_policy"] is None
    assert client.request["heartbeat_timeout_s"] == 17
    assert "payload" not in client.kwargs["memo"]
    assert client.kwargs["memo"]["payload_hash"]


def test_activity_heartbeat_timeout_matches_lease_timeout(monkeypatch) -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    from rag_foundry_worker.jobs import temporal_workflow

    captured = {}

    async def execute_activity(*args, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(temporal_workflow.workflow, "execute_activity", execute_activity)
    request = {
        "retry": {"backoff_s": 1, "backoff_factor": 2, "max_backoff_s": 60, "max_attempts": 3},
        "heartbeat_timeout_s": 17,
    }
    asyncio.run(temporal_workflow.RagJobWorkflow().run(request))
    assert captured["heartbeat_timeout"].total_seconds() == 17


def test_describe_mapping_uses_pending_activity_attempt_and_failure_type() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    from temporalio.api.failure.v1 import ApplicationFailureInfo, Failure
    from temporalio.api.workflow.v1 import PendingActivityInfo

    class Converter:
        async def decode(self, values):
            return [
                {"tenant_id": SCOPE.tenant_id, "project_id": SCOPE.project_id},
                datetime(2026, 1, 1, tzinfo=UTC),
                datetime(2026, 1, 1, tzinfo=UTC),
            ]

    engine = object.__new__(temporal.TemporalJobEngine)
    engine.client = SimpleNamespace(data_converter=Converter())
    engine._records = {}

    def handle(*, started, pending, failure=None, status="RUNNING", history_length=1):
        memo = SimpleNamespace(fields={"scope": object(), "created_at": object(), "run_at": object()})
        raw = SimpleNamespace(memo=memo, history_length=history_length)
        raw_description = SimpleNamespace(pending_activities=pending)
        description = SimpleNamespace(
            id="workflow",
            run_id="run",
            status=status,
            start_time=started,
            close_time=None,
            raw_info=raw,
            raw_description=raw_description,
        )

        async def describe():
            return description

        return SimpleNamespace(describe=describe)

    async def record(handle_obj):
        return await engine._record_from_handle("workflow", SCOPE, handle_obj)

    queued = asyncio.run(record(handle(started=None, pending=[], history_length=0)))
    assert queued.status.value == "queued" and queued.attempt == 0
    not_yet_polled = asyncio.run(record(handle(started=datetime(2026, 1, 1, tzinfo=UTC), pending=[])))
    assert not_yet_polled.attempt == 0

    failure = Failure(application_failure_info=ApplicationFailureInfo(type="scope_denied"))
    running = asyncio.run(
        record(handle(started=datetime(2026, 1, 1, tzinfo=UTC), pending=[PendingActivityInfo(attempt=2)]))
    )
    assert running.attempt == 2
    failed = asyncio.run(
        record(
            handle(
                started=datetime(2026, 1, 1, tzinfo=UTC),
                pending=[PendingActivityInfo(attempt=3, last_failure=failure)],
                status="FAILED",
            )
        )
    )
    assert failed.last_error_code == "scope_denied"


def test_failure_type_accepts_decoded_application_error() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    error = temporal.ApplicationError("failed", type="handler_failed")
    assert temporal._failure_type(error) == "handler_failed"


@pytest.mark.parametrize("error_code", ["job_handler_error", "scope_denied"])
def test_closed_failed_workflow_maps_close_failure(error_code: str) -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")

    class Handle:
        async def describe(self):
            memo = SimpleNamespace(fields={})
            raw = SimpleNamespace(memo=memo, history_length=1)
            return SimpleNamespace(
                id="workflow",
                run_id="run",
                status="FAILED",
                start_time=datetime(2026, 1, 1, tzinfo=UTC),
                close_time=datetime(2026, 1, 1, tzinfo=UTC),
                raw_info=raw,
                raw_description=SimpleNamespace(pending_activities=[]),
            )

        async def result(self):
            cause = temporal.ApplicationError("safe message", type=error_code)
            raise temporal.WorkflowFailureError(cause=cause)

    engine = object.__new__(temporal.TemporalJobEngine)
    engine._records = {
        "workflow": {
            "scope": SCOPE,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            "run_at": datetime(2026, 1, 1, tzinfo=UTC),
        }
    }
    failed = asyncio.run(engine._record_from_handle("workflow", SCOPE, Handle()))
    assert failed.status.value == "failed"
    assert failed.last_error_code == error_code


def test_schedule_action_uses_required_sdk_fields_and_no_workflow_retry_policy() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")

    class Payload(BaseModel):
        value: int

    class Handler:
        payload_model = Payload

        async def run(self, ctx, payload):
            return None

    class Client:
        async def create_schedule(self, schedule_id, schedule, **kwargs):
            self.schedule_id = schedule_id
            self.schedule = schedule
            self.kwargs = kwargs

        async def list_schedules(self):
            return _AsyncItems([])

    registry = JobRegistry()
    registry.register("test", Handler())
    client = Client()
    engine = temporal.TemporalJobEngine(client, registry, object(), lambda: datetime(2026, 1, 1, tzinfo=UTC))
    result = asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="0 * * * *", payload={"value": 1}))
    assert client.schedule_id == result["schedule_id"]
    assert client.schedule.action.id == result["schedule_id"]
    assert client.schedule.action.retry_policy is None


def _closed_handle(status, *, reason=None, pending=(), activity_started=False):
    """A fake handle for a closed or running workflow; `reason` sets the terminated close event."""
    from temporalio.api.history.v1 import (
        ActivityTaskStartedEventAttributes,
        HistoryEvent,
        WorkflowExecutionTerminatedEventAttributes,
    )

    calls = []

    class Handle:
        async def describe(self):
            return SimpleNamespace(
                id="workflow",
                run_id="run",
                status=status,
                start_time=datetime(2026, 1, 1, tzinfo=UTC),
                close_time=None,
                raw_info=SimpleNamespace(memo=SimpleNamespace(fields={}), history_length=1),
                raw_description=SimpleNamespace(pending_activities=list(pending)),
            )

        async def fetch_history(self, **kwargs):
            calls.append(("fetch_history", kwargs))
            events = []
            if activity_started:
                started = ActivityTaskStartedEventAttributes(attempt=1)
                events.append(HistoryEvent(activity_task_started_event_attributes=started))
            if reason is not None:
                attrs = WorkflowExecutionTerminatedEventAttributes(reason=reason)
                events.append(HistoryEvent(workflow_execution_terminated_event_attributes=attrs))
            return SimpleNamespace(events=events)

        async def terminate(self, *, reason=None):
            calls.append(("terminate", reason))

        async def cancel(self):
            calls.append(("cancel",))

        async def result(self):
            return None

    return Handle(), calls


def _engine_with_record():
    engine = object.__new__(temporal.TemporalJobEngine)
    engine._records = {
        "workflow": {
            "scope": SCOPE,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            "run_at": datetime(2026, 1, 1, tzinfo=UTC),
        }
    }
    return engine


def test_terminated_by_cancel_reads_as_cancelled_with_no_attempt() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    engine = _engine_with_record()
    handle, calls = _closed_handle("TERMINATED", reason=temporal._CANCEL_REASON)
    record = asyncio.run(engine._record_from_handle("workflow", SCOPE, handle))
    assert record.status.value == "cancelled" and record.attempt == 0
    assert calls[0][1]["event_filter_type"] == temporal.WorkflowHistoryEventFilterType.ALL_EVENT


def test_terminated_by_cancel_after_activity_start_reports_attempt() -> None:
    # Race window in cancel(): an activity started between describe and terminate. Never claim "did not run".
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    engine = _engine_with_record()
    handle, _ = _closed_handle("TERMINATED", reason=temporal._CANCEL_REASON, activity_started=True)
    record = asyncio.run(engine._record_from_handle("workflow", SCOPE, handle))
    assert record.status.value == "cancelled" and record.attempt == 1


@pytest.mark.parametrize("reason", [None, "operator stopped it"])
def test_other_termination_stays_failed(reason) -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    engine = _engine_with_record()
    handle, _ = _closed_handle("TERMINATED", reason=reason)
    record = asyncio.run(engine._record_from_handle("workflow", SCOPE, handle))
    assert record.status.value == "failed"


def test_cancel_before_any_activity_terminates_with_fixed_reason() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    handle, calls = _closed_handle("RUNNING")
    engine = _engine_with_record()
    engine.client = SimpleNamespace(get_workflow_handle=lambda job_id: handle)
    engine.cancel_timeout_s = 0.01
    asyncio.run(engine.cancel("workflow", SCOPE))
    assert ("terminate", temporal._CANCEL_REASON) in calls and ("cancel",) not in calls


def test_cancel_with_only_scheduled_first_attempt_terminates() -> None:
    # The first workflow task ran, so the activity is pending but SCHEDULED: no worker has picked it up.
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    from temporalio.api.enums.v1 import PendingActivityState
    from temporalio.api.workflow.v1 import PendingActivityInfo

    scheduled = PendingActivityInfo(attempt=1, state=PendingActivityState.PENDING_ACTIVITY_STATE_SCHEDULED)
    handle, calls = _closed_handle("RUNNING", pending=[scheduled])
    engine = _engine_with_record()
    engine.client = SimpleNamespace(get_workflow_handle=lambda job_id: handle)
    engine.cancel_timeout_s = 0.01
    asyncio.run(engine.cancel("workflow", SCOPE))
    assert ("terminate", temporal._CANCEL_REASON) in calls and ("cancel",) not in calls


@pytest.mark.parametrize(
    ("state_name", "attempt"),
    [("PENDING_ACTIVITY_STATE_STARTED", 1), ("PENDING_ACTIVITY_STATE_SCHEDULED", 2)],
)
def test_cancel_with_started_or_retrying_activity_requests_cancel_not_terminate(state_name, attempt) -> None:
    # A started handler, or a retry whose earlier attempt may have left a sandbox, goes through cancellation.
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    from temporalio.api.enums.v1 import PendingActivityState
    from temporalio.api.workflow.v1 import PendingActivityInfo

    item = PendingActivityInfo(attempt=attempt, state=PendingActivityState.Value(state_name))
    handle, calls = _closed_handle("RUNNING", pending=[item])
    engine = _engine_with_record()
    engine.client = SimpleNamespace(get_workflow_handle=lambda job_id: handle)
    engine.cancel_timeout_s = 0.01  # bounded wait: returns the current record when the workflow stays open
    record = asyncio.run(engine.cancel("workflow", SCOPE))
    assert ("cancel",) in calls and not any(c[0] == "terminate" for c in calls)
    assert record.status.value == "running"


def test_activity_heartbeats_while_handler_runs(monkeypatch) -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    beats = []
    monkeypatch.setattr(temporal.activity, "heartbeat", lambda *details: beats.append(details))
    monkeypatch.setattr(temporal, "_HEARTBEAT_THROTTLE", temporal.timedelta(milliseconds=20))

    async def go():
        child = asyncio.create_task(asyncio.sleep(0.1))
        await temporal._heartbeat_until_done(child, 3)
        return child.done()

    assert asyncio.run(go()) is True
    assert len(beats) >= 3 and set(beats) == {(3,)}


class _DrainClient:
    """describe() reports RUNNING for the first `open_polls` calls per job, then COMPLETED."""

    def __init__(self, open_polls):
        self.open_polls = dict(open_polls)
        self.polls = {}

    def get_workflow_handle(self, job_id):
        async def describe():
            self.polls[job_id] = self.polls.get(job_id, 0) + 1
            still_open = self.polls[job_id] <= self.open_polls.get(job_id, 0)
            return SimpleNamespace(status="RUNNING" if still_open else "COMPLETED")

        return SimpleNamespace(describe=describe)


def _drain_engine(client, timeout_s=2.0):
    engine = object.__new__(temporal.TemporalJobEngine)
    engine.client = client
    engine._inflight = set()
    engine._ended = {}
    engine.drain_timeout_s = timeout_s
    return engine


def test_drain_waits_until_ended_workflow_closes() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    client = _DrainClient({"job": 2})
    engine = _drain_engine(client)

    async def go():
        engine._inflight.add("job")
        engine._activity_ended("job")
        await engine._drain()

    asyncio.run(go())
    assert client.polls["job"] == 3 and engine._ended == {} and engine._inflight == set()


def test_drain_waits_for_inflight_activity_to_end() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    client = _DrainClient({})
    engine = _drain_engine(client)

    async def go():
        engine._inflight.add("job")
        drain = asyncio.create_task(engine._drain())
        await asyncio.sleep(0.15)
        assert not drain.done()  # the handler has not returned yet
        engine._activity_ended("job")
        await asyncio.wait_for(drain, 1)

    asyncio.run(go())
    assert client.polls["job"] == 1


def test_drain_is_bounded_and_keeps_open_entries() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    client = _DrainClient({"job": 10_000})
    engine = _drain_engine(client, timeout_s=0.2)

    async def go():
        engine._activity_ended("job")
        start = asyncio.get_running_loop().time()
        await engine._drain()
        return asyncio.get_running_loop().time() - start

    assert asyncio.run(go()) < 1.0
    assert "job" in engine._ended  # not cleared: another run_worker on this engine may still wait for it


def test_ended_map_prunes_old_entries() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    engine = _drain_engine(_DrainClient({}), timeout_s=10.0)

    async def go():
        now = asyncio.get_running_loop().time()
        engine._ended = {"old": now - 11.0, "recent": now - 1.0}
        engine._activity_ended("new")

    asyncio.run(go())
    assert set(engine._ended) == {"recent", "new"}


def _plain_handler(timeout_s=None):
    class Payload(BaseModel):
        value: int

    class Handler:
        payload_model = Payload
        needs_sandbox = None

        async def run(self, ctx, payload):
            await asyncio.sleep(3600)

    handler = Handler()
    if timeout_s is not None:
        handler.timeout_s = timeout_s
    return handler


def test_request_and_schedule_carry_timeout_only_for_timed_handlers() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    requests = []

    class Handle:
        async def describe(self):
            raise RuntimeError("stop after start")

    class Client:
        async def start_workflow(self, workflow, request, **kwargs):
            requests.append(request)
            return Handle()

        async def create_schedule(self, schedule_id, schedule, **kwargs):
            requests.append(schedule.action.args[0])

        async def list_schedules(self):
            return _AsyncItems([])

    registry = JobRegistry()
    registry.register("timed", _plain_handler(12.5))
    registry.register("plain", _plain_handler())
    now = datetime(2026, 1, 1, tzinfo=UTC)
    engine = temporal.TemporalJobEngine(Client(), registry, object(), lambda: now)
    for index, job_type in enumerate(("timed", "plain")):
        spec = JobSpec(job_type=job_type, scope=SCOPE, payload={"value": 1}, idempotency_key=f"k{index}", run_at=now)
        with pytest.raises(JobError):
            asyncio.run(engine.enqueue(spec))
        asyncio.run(engine.add_schedule(SCOPE, job_type=job_type, cron="0 * * * *", payload={"value": 1}))
    start_timed, schedule_timed, start_plain, schedule_plain = requests
    assert start_timed["timeout_s"] == 12.5 and schedule_timed["timeout_s"] == 12.5
    assert "timeout_s" not in start_plain and "timeout_s" not in schedule_plain


def test_schedule_id_is_unchanged_by_timeout() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    ids = []

    class Client:
        async def create_schedule(self, schedule_id, schedule, **kwargs):
            ids.append(schedule_id)

        async def list_schedules(self):
            return _AsyncItems([])

    for timeout in (None, 99):
        registry = JobRegistry()
        registry.register("job", _plain_handler(timeout))
        engine = temporal.TemporalJobEngine(Client(), registry, object(), lambda: datetime(2026, 1, 1, tzinfo=UTC))
        asyncio.run(engine.add_schedule(SCOPE, job_type="job", cron="0 * * * *", payload={"value": 1}))
    assert ids[0] == ids[1]


def test_activity_start_to_close_with_and_without_timeout() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    from rag_foundry_worker.jobs.temporal_workflow import activity_start_to_close

    assert activity_start_to_close({"heartbeat_timeout_s": 17}).total_seconds() == 86400
    assert activity_start_to_close({"timeout_s": 100, "heartbeat_timeout_s": 17}).total_seconds() == 147
    assert activity_start_to_close({"timeout_s": 100}).total_seconds() == 160


def test_activity_raises_retryable_job_timeout_for_hung_handler(monkeypatch) -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")

    class Guard:
        async def check(self, scope):
            return None

    registry = JobRegistry()
    registry.register("hung", _plain_handler(0.05))
    engine = temporal.TemporalJobEngine(SimpleNamespace(), registry, Guard(), lambda: datetime.now(UTC))
    info = SimpleNamespace(workflow_id="wf", workflow_run_id="run", attempt=1)
    monkeypatch.setattr(temporal.activity, "info", lambda: info)
    monkeypatch.setattr(temporal.activity, "heartbeat", lambda *details: None)
    request = {
        "job_id": "job-id",
        "run_id": "run",
        "job_type": "hung",
        "payload": {"value": 1},
        "scope": {"tenant_id": SCOPE.tenant_id, "project_id": SCOPE.project_id},
        "timeout_s": 0.05,
    }
    with pytest.raises(temporal.ApplicationError) as exc:
        asyncio.run(engine._run_activity(request))
    assert exc.value.type == "job_timeout" and exc.value.non_retryable is False


def test_failure_type_maps_timeouts_and_is_always_str() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    from temporalio.api.enums.v1 import TimeoutType as ProtoTimeoutType
    from temporalio.api.failure.v1 import Failure, TimeoutFailureInfo
    from temporalio.exceptions import TimeoutError as TemporalTimeoutError
    from temporalio.exceptions import TimeoutType

    def sdk(kind):
        return TemporalTimeoutError("t", type=kind, last_heartbeat_details=[])

    assert temporal._failure_type(sdk(TimeoutType.START_TO_CLOSE)) == "job_timeout"
    assert temporal._failure_type(sdk(TimeoutType.SCHEDULE_TO_CLOSE)) == "job_timeout"
    assert temporal._failure_type(sdk(TimeoutType.HEARTBEAT)) == "job_lease_lost"
    assert temporal._failure_type(sdk(TimeoutType.SCHEDULE_TO_START)) == "job_handler_error"
    start = Failure(timeout_failure_info=TimeoutFailureInfo(timeout_type=ProtoTimeoutType.TIMEOUT_TYPE_START_TO_CLOSE))
    assert temporal._failure_type(start) == "job_timeout"
    beat = Failure(timeout_failure_info=TimeoutFailureInfo(timeout_type=ProtoTimeoutType.TIMEOUT_TYPE_HEARTBEAT))
    assert temporal._failure_type(beat) == "job_lease_lost"
    for kind in (TimeoutType.START_TO_CLOSE, TimeoutType.HEARTBEAT, TimeoutType.SCHEDULE_TO_START):
        assert isinstance(temporal._failure_type(sdk(kind)), str)


def test_closed_workflow_reports_final_attempt_from_history() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")
    from temporalio.api.history.v1 import ActivityTaskStartedEventAttributes, HistoryEvent

    engine = _engine_with_record()
    handle, _ = _closed_handle("COMPLETED")

    async def fetch_history(**kwargs):
        events = [
            HistoryEvent(activity_task_started_event_attributes=ActivityTaskStartedEventAttributes(attempt=attempt))
            for attempt in (2, 3)
        ]
        return SimpleNamespace(events=events)

    handle.fetch_history = fetch_history
    record = asyncio.run(engine._record_from_handle("workflow", SCOPE, handle))
    assert record.status.value == "succeeded" and record.attempt == 3


def _default_converter():
    from temporalio.converter import DataConverter

    return DataConverter.default


def test_client_list_schedules_is_a_coroutine_function() -> None:
    _need_temporal()
    import inspect

    from temporalio.client import Client

    # The fakes make `list_schedules` async; this fails if the SDK shape changes and the fakes drift.
    assert inspect.iscoroutinefunction(Client.list_schedules)


class _FakeScheduleClient:
    """Schedule-side Temporal client fake: create/update/list/describe/delete over one dict."""

    def __init__(self):
        self.schedules = {}
        self.created, self.updated, self.deleted = [], [], []
        self.delete_error = None
        self.update_error = None

    async def create_schedule(self, schedule_id, schedule, **kwargs):
        if schedule_id in self.schedules:
            raise temporal.ScheduleAlreadyRunningError()
        self.created.append(schedule_id)
        self.schedules[schedule_id] = {
            "scope": kwargs["memo"]["scope"],
            "cron": schedule.spec.cron_expressions[0],
            "paused": False,
            "action": schedule.action,
        }

    async def list_schedules(self):
        async def memo(scope):
            return {"scope": scope}

        return _AsyncItems(
            [
                SimpleNamespace(id=sid, memo=(lambda scope=row["scope"]: memo(scope)))
                for sid, row in list(self.schedules.items())
            ]
        )

    def get_schedule_handle(self, schedule_id):
        client = self

        class Handle:
            async def describe(self):
                row = client.schedules[schedule_id]
                return SimpleNamespace(
                    schedule=SimpleNamespace(action=row["action"]), data_converter=_default_converter()
                )

            async def update(self, updater):
                if client.update_error is not None:
                    raise client.update_error
                row = client.schedules[schedule_id]
                schedule = SimpleNamespace(action=row["action"], spec=None, state=SimpleNamespace(paused=row["paused"]))
                result = updater(SimpleNamespace(description=SimpleNamespace(schedule=schedule)))
                client.updated.append(schedule_id)
                row["action"] = result.schedule.action
                row["cron"] = result.schedule.spec.cron_expressions[0]
                assert result.schedule.state.paused is row["paused"]

            async def delete(self):
                if client.delete_error is not None:
                    raise client.delete_error
                client.deleted.append(schedule_id)
                client.schedules.pop(schedule_id)

        return Handle()

    def seed_legacy(self, schedule_id, scope, job_type, *, encoded=False):
        request = {"job_type": job_type, "payload": {"value": 1}}
        # A described real action carries raw payloads; `encoded` mimics that so the decode path runs.
        args = asyncio.run(_default_converter().encode([request])) if encoded else [request]
        self.schedules[schedule_id] = {
            "scope": {"tenant_id": scope.tenant_id, "project_id": scope.project_id},
            "cron": "0 1 * * *",
            "paused": False,
            "action": SimpleNamespace(args=args),
        }


_OTHER_SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="3e0f9a8b-7c6d-4b4e-9f30-1d2c3b4e5f60",
)


def _schedule_engine(client):
    registry = JobRegistry()
    registry.register("test", _plain_handler())
    registry.register("other", _plain_handler())
    return temporal.TemporalJobEngine(client, registry, object(), lambda: datetime(2026, 1, 1, tzinfo=UTC))


def _need_temporal() -> None:
    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")


def test_cron_change_updates_one_schedule_without_second_create() -> None:
    _need_temporal()
    client = _FakeScheduleClient()
    engine = _schedule_engine(client)
    first = asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="0 * * * *", payload={"value": 1}))
    second = asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="30 * * * *", payload={"value": 2}))
    assert first["schedule_id"] == second["schedule_id"]
    assert client.created == [first["schedule_id"]] and client.updated == [first["schedule_id"]]
    row = client.schedules[first["schedule_id"]]
    assert row["cron"] == "30 * * * *" and row["action"].args[0]["payload"] == {"value": 2}
    assert row["action"].retry_policy is None
    third = asyncio.run(engine.add_schedule(_OTHER_SCOPE, job_type="test", cron="0 * * * *", payload={"value": 1}))
    assert third["schedule_id"] != first["schedule_id"]
    other_type = asyncio.run(engine.add_schedule(SCOPE, job_type="other", cron="0 * * * *", payload={"value": 1}))
    assert other_type["schedule_id"] != first["schedule_id"]


def test_update_keeps_pause_state() -> None:
    _need_temporal()
    client = _FakeScheduleClient()
    engine = _schedule_engine(client)
    result = asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="0 * * * *", payload={"value": 1}))
    client.schedules[result["schedule_id"]]["paused"] = True
    asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="5 * * * *", payload={"value": 1}))
    assert client.schedules[result["schedule_id"]]["paused"] is True


def test_legacy_schedule_with_encoded_action_args_is_decoded_and_matched_by_type() -> None:
    _need_temporal()
    client = _FakeScheduleClient()
    client.seed_legacy("rag-schedule-old-same", SCOPE, "test", encoded=True)
    client.seed_legacy("rag-schedule-old-other", SCOPE, "other", encoded=True)
    engine = _schedule_engine(client)
    result = asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="0 * * * *", payload={"value": 1}))
    assert client.deleted == ["rag-schedule-old-same"]
    assert set(client.schedules) == {result["schedule_id"], "rag-schedule-old-other"}


def test_legacy_schedule_of_same_scope_and_type_is_deleted_others_kept() -> None:
    _need_temporal()
    client = _FakeScheduleClient()
    client.seed_legacy("rag-schedule-old-cron", SCOPE, "test")
    client.seed_legacy("rag-schedule-foreign", _OTHER_SCOPE, "test")
    client.seed_legacy("rag-schedule-other-type", SCOPE, "other")
    client.seed_legacy("unrelated-id", SCOPE, "test")
    engine = _schedule_engine(client)
    result = asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="0 * * * *", payload={"value": 1}))
    assert client.deleted == ["rag-schedule-old-cron"]
    assert set(client.schedules) == {
        result["schedule_id"],
        "rag-schedule-foreign",
        "rag-schedule-other-type",
        "unrelated-id",
    }


def test_legacy_delete_not_found_is_ignored_other_errors_map() -> None:
    _need_temporal()
    from temporalio.service import RPCError, RPCStatusCode

    client = _FakeScheduleClient()
    client.seed_legacy("rag-schedule-old", SCOPE, "test")
    client.delete_error = RPCError("gone", RPCStatusCode.NOT_FOUND, b"")
    engine = _schedule_engine(client)
    asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="0 * * * *", payload={"value": 1}))
    client.delete_error = RPCError("down", RPCStatusCode.UNAVAILABLE, b"")
    client.seed_legacy("rag-schedule-old2", SCOPE, "test")
    with pytest.raises(JobError) as error:
        asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="1 * * * *", payload={"value": 1}))
    assert error.value.code == "job_store_unavailable"


def test_schedule_update_failure_maps_to_job_store_unavailable() -> None:
    _need_temporal()
    client = _FakeScheduleClient()
    engine = _schedule_engine(client)
    asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="0 * * * *", payload={"value": 1}))
    client.update_error = RuntimeError("secret detail")
    with pytest.raises(JobError) as error:
        asyncio.run(engine.add_schedule(SCOPE, job_type="test", cron="1 * * * *", payload={"value": 1}))
    assert error.value.code == "job_store_unavailable"


def test_scheduled_fire_context_gets_the_workflow_id(monkeypatch) -> None:
    _need_temporal()
    seen = []

    class Guard:
        async def check(self, scope):
            return None

    class Handler:
        payload_model = _plain_handler().payload_model

        async def run(self, ctx, payload):
            seen.append(ctx.job_id)

    registry = JobRegistry()
    registry.register("fire", Handler())
    engine = temporal.TemporalJobEngine(SimpleNamespace(), registry, Guard(), lambda: datetime.now(UTC))
    fire_id = "rag-schedule-abc-2026-01-01T00:00:00Z"
    monkeypatch.setattr(
        temporal.activity, "info", lambda: SimpleNamespace(workflow_id=fire_id, workflow_run_id="run", attempt=1)
    )
    monkeypatch.setattr(temporal.activity, "heartbeat", lambda *details: None)
    request = {
        "job_id": "rag-schedule-abc",
        "run_id": "rag-schedule-abc",
        "job_type": "fire",
        "payload": {"value": 1},
        "scope": {"tenant_id": SCOPE.tenant_id, "project_id": SCOPE.project_id},
    }
    asyncio.run(engine._run_activity(request))
    assert seen == [fire_id]
