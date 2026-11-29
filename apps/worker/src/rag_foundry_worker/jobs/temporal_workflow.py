"""Replay-safe Temporal workflow definition; imports only SDK and stdlib."""

from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.workflow import ActivityCancellationType


@workflow.defn(name="RagJobWorkflow")
class RagJobWorkflow:
    @workflow.run
    async def run(self, request: dict[str, Any]) -> None:
        policy = request["retry"]
        await workflow.execute_activity(
            "rag_job_activity",
            request,
            start_to_close_timeout=timedelta(days=1),
            heartbeat_timeout=timedelta(seconds=request.get("heartbeat_timeout_s", 30)),
            cancellation_type=ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            retry_policy=RetryPolicy(
                initial_interval=timedelta(seconds=policy["backoff_s"]),
                backoff_coefficient=policy["backoff_factor"],
                maximum_interval=timedelta(seconds=policy["max_backoff_s"]),
                maximum_attempts=policy["max_attempts"],
            ),
        )
