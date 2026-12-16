"""Synchronous run route."""

from fastapi import FastAPI
from rag_foundry_contracts.run_events import decimal_string
from rag_foundry_contracts.runs import RunRequest, RunResponse
from rag_foundry_contracts.usage import RunEstimateView, StepEstimateView

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import RunsDep
from rag_foundry_api.errors import api_error


async def create_run(project_id: str, body: RunRequest, auth: Auth, service: RunsDep) -> RunResponse:
    scope = auth.scope_for(project_id)
    if service is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return await service.run(scope, body, actor=auth.actor_id)


def _usd(value):
    return None if value is None else decimal_string(value)


async def estimate_run(project_id: str, body: RunRequest, auth: Auth, service: RunsDep) -> RunEstimateView:
    scope = auth.scope_for(project_id)
    if service is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return estimate_view(await service.estimate(scope, body, actor=auth.actor_id))


def estimate_view(result) -> RunEstimateView:
    estimate = result.estimate
    return RunEstimateView(
        steps=tuple(
            StepEstimateView(
                step=step.step,
                model_profile_id=step.model_profile_id,
                provider=step.provider,
                local=step.local,
                max_input_tokens=step.max_input_tokens,
                max_output_tokens=step.max_output_tokens,
                max_usd=_usd(step.max_usd),
            )
            for step in estimate.steps
        ),
        total_max_usd=_usd(estimate.total_max_usd),
        paid_steps=estimate.paid_steps,
        monthly_cap_usd=_usd(result.monthly_cap_usd),
        blocked_by_cap=result.blocked_by_cap,
        question_cap_usd=_usd(result.question_cap_usd),
        blocked_reason=result.blocked_reason,
    )


def register_run_routes(app: FastAPI) -> None:
    app.add_api_route("/api/v1/projects/{project_id}/runs", create_run, methods=["POST"], response_model=RunResponse)
    app.add_api_route(
        "/api/v1/projects/{project_id}/runs:estimate",
        estimate_run,
        methods=["POST"],
        response_model=RunEstimateView,
    )
