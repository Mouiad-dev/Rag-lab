"""Read and review persisted Tech Scout runs and proposals."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Literal

from fastapi import FastAPI, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from rag_foundry_domain import NotFoundError
from rag_foundry_jobs.models import JobSpec, RetryPolicy
from rag_foundry_jobs.ports import JobError
from rag_foundry_scout.job import SCOUT_JOB_TYPE
from rag_foundry_scout.models import Proposal, ScoutReport
from rag_foundry_scout.ports import DecideOutcome, ScoutStoreError
from rag_foundry_techniques.catalogue import TechniqueEntry

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import JobsDep, ScoutStoreDep, SettingsDep
from rag_foundry_api.errors import api_error
from rag_foundry_api.views import JobAccepted

logger = logging.getLogger(__name__)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    decision: Literal["accept", "reject", "defer"]
    reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def reject_requires_reason(self) -> DecisionRequest:
        if self.decision == "reject" and not (self.reason and self.reason.strip()):
            raise ValueError("reject requires a reason")
        return self


class RunNowRequest(BaseModel):
    """Only the dry/live mode is caller-controlled; caps, models and scope are never accepted."""

    model_config = ConfigDict(extra="forbid", strict=True)

    dry_run: StrictBool


class DecisionView(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    proposal_id: str
    decision: Literal["accepted", "rejected", "deferred"]
    actor: str
    reason: str | None
    decided_at: datetime


class RunDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    report: ScoutReport
    markdown: str


class CataloguePatchValue(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: None
    name: str
    category: str
    family: str
    phase: int
    roadmap_step: str
    legacy_milestone: str
    status: str
    catalog_status: str
    mechanism: str
    acceptance: str
    requirements_note: str
    primary_source: str | None
    date_added: str
    implementation_path: str | None
    evidence_path: str | None
    production_eligible: bool
    design_reference: str | None


class CataloguePatchOperation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    op: Literal["add"]
    path: Literal["/techniques/-"]
    value: CataloguePatchValue


async def list_scout_runs(
    project_id: str,
    auth: Auth,
    store: ScoutStoreDep,
    limit: int = Query(default=20, ge=1, le=50),
) -> list[ScoutReport]:
    scope = auth.scope_for(project_id)
    store = _store(store)
    try:
        reports = await store.list_runs(scope)
    except ScoutStoreError as exc:
        raise _store_error(exc) from None
    reports = sorted(reports, key=lambda report: (report.started_at, report.run_id), reverse=True)
    return reports[:limit]


async def get_scout_run(project_id: str, run_id: str, auth: Auth, store: ScoutStoreDep) -> RunDetail:
    scope = auth.scope_for(project_id)
    store = _store(store)
    try:
        report = await store.get_run(scope, run_id)
        if report is None:
            raise NotFoundError()
        markdown = await store.get_run_markdown(scope, run_id)
    except ScoutStoreError as exc:
        raise _store_error(exc) from None
    if markdown is None:
        raise NotFoundError()
    return RunDetail(report=report, markdown=markdown)


async def list_scout_proposals(
    project_id: str,
    auth: Auth,
    store: ScoutStoreDep,
    status: Literal["proposed", "accepted", "rejected", "deferred"] | None = None,
) -> tuple[Proposal, ...]:
    scope = auth.scope_for(project_id)
    store = _store(store)
    try:
        return await store.list_proposals(scope, status)
    except ScoutStoreError as exc:
        raise _store_error(exc) from None


async def decide_scout_proposal(
    project_id: str,
    proposal_id: str,
    body: DecisionRequest,
    auth: Auth,
    store: ScoutStoreDep,
) -> Proposal:
    scope = auth.scope_for(project_id)
    store = _store(store)
    decision = {"accept": "accepted", "reject": "rejected", "defer": "deferred"}[body.decision]
    try:
        current = next((p for p in await store.list_proposals(scope) if p.proposal_id == proposal_id), None)
        if current is None:
            raise NotFoundError()
        outcome = await store.decide(
            scope,
            proposal_id,
            decision,
            body.reason,
            auth.actor_id,
            datetime.now(UTC),
            expected_status=current.status,
        )
        if outcome == DecideOutcome.NOT_FOUND:
            raise NotFoundError()
        if outcome == DecideOutcome.ALREADY_DECIDED:
            audit = await store.decision_audit(scope, proposal_id)
            if audit is not None and audit.decision == decision and audit.actor == auth.actor_id:
                # Identical retry by the same reviewer: no write, audit stays as first recorded.
                replayed = next((p for p in await store.list_proposals(scope) if p.proposal_id == proposal_id), None)
                if replayed is None:
                    raise NotFoundError()
                return replayed
            raise api_error(409, "proposal_already_decided", "proposal already decided")
        if outcome == DecideOutcome.LOST_RACE:
            raise api_error(409, "proposal_decision_conflict", "proposal decision conflict")
        updated = next((p for p in await store.list_proposals(scope) if p.proposal_id == proposal_id), None)
        if updated is None:
            raise NotFoundError()
        return updated
    except ScoutStoreError as exc:
        raise _store_error(exc) from None


async def get_scout_proposal_decision(
    project_id: str, proposal_id: str, auth: Auth, store: ScoutStoreDep
) -> DecisionView:
    scope = auth.scope_for(project_id)
    store = _store(store)
    try:
        proposal = next((p for p in await store.list_proposals(scope) if p.proposal_id == proposal_id), None)
        if proposal is None:
            raise NotFoundError()
        audit = await store.decision_audit(scope, proposal_id)
    except ScoutStoreError as exc:
        raise _store_error(exc) from None
    if audit is None:
        raise api_error(404, "proposal_not_decided", "proposal has no decision yet")
    return DecisionView(
        proposal_id=audit.proposal_id,
        decision=audit.decision,
        actor=audit.actor,
        reason=audit.reason,
        decided_at=audit.decided_at,
    )


async def get_scout_catalogue_patch(
    project_id: str, proposal_id: str, auth: Auth, store: ScoutStoreDep
) -> list[CataloguePatchOperation]:
    scope = auth.scope_for(project_id)
    store = _store(store)
    try:
        proposal = next((p for p in await store.list_proposals(scope) if p.proposal_id == proposal_id), None)
    except ScoutStoreError as exc:
        raise _store_error(exc) from None
    if proposal is None:
        raise NotFoundError()
    if proposal.status != "accepted":
        raise api_error(409, "proposal_not_accepted", "proposal is not accepted")
    draft = proposal.draft
    value = {
        "id": None,
        "name": draft.name,
        "category": draft.category,
        "family": draft.family,
        "phase": draft.phase,
        "roadmap_step": draft.roadmap_step or "unassigned",
        "legacy_milestone": "",
        "status": "planned",
        "catalog_status": "accepted",
        "mechanism": draft.mechanism,
        "acceptance": draft.acceptance,
        "requirements_note": draft.requirements_note or "",
        "primary_source": proposal.claims[0].source_url,
        "date_added": "",  # set from the decision record below
        "implementation_path": None,
        "evidence_path": None,
        "production_eligible": False,
        "design_reference": None,
    }
    # Keep this guard close to the boundary: patch values must always track the catalogue schema.
    if value.keys() != TechniqueEntry.model_fields.keys():
        raise api_error(500, "catalogue_patch_invalid", "catalogue patch is invalid")
    try:
        audit = await store.decision_audit(scope, proposal_id)
    except ScoutStoreError as exc:
        raise _store_error(exc) from None
    if audit is None:
        raise api_error(500, "decision_audit_missing", "proposal decision record is unavailable")
    value["date_added"] = audit.decided_at.date().isoformat()
    return [CataloguePatchOperation(op="add", path="/techniques/-", value=CataloguePatchValue(**value))]


async def run_scout_now(
    project_id: str,
    body: RunNowRequest,
    auth: Auth,
    jobs: JobsDep,
    settings: SettingsDep,
) -> JobAccepted:
    scope = auth.scope_for(project_id)
    if "admin" not in auth.roles:
        raise api_error(403, "admin_required", "admin role is required")
    if settings.job_engine != "postgres":
        raise api_error(503, "engine_unavailable", "job engine is unavailable")
    if settings.scout_config_path is None:
        raise api_error(503, "scout_not_configured", "tech scout is not configured")
    if jobs is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    now = datetime.now(UTC)
    mode = "dry" if body.dry_run else "live"
    try:
        record = await jobs.enqueue(
            JobSpec(
                job_type=SCOUT_JOB_TYPE,
                scope=scope,
                payload={"dry_run": body.dry_run},
                idempotency_key=f"scout-run-now:{mode}:{now:%Y%m%d%H}",
                run_at=now,
                retry=RetryPolicy(),
            )
        )
    except JobError as exc:
        if exc.code in {"job_not_found", "scope_denied", "job_scope_mismatch"}:
            raise api_error(404, "not_found", "not found") from None
        if exc.code == "engine_unavailable":
            raise api_error(503, exc.code, "job engine is unavailable") from None
        if exc.code in {"job_store_unavailable", "database_url_missing"}:
            raise api_error(503, "storage_unavailable", "storage is unavailable") from None
        raise api_error(422, exc.code, "job request is invalid") from None
    logger.info("scout run-now enqueued job_id=%s code=accepted", record.job_id)
    return JobAccepted(job_id=record.job_id, status=record.status)


def _store(store):
    if store is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return store


def _store_error(exc: ScoutStoreError):
    if exc.code == "scout_store_unavailable":
        return api_error(503, "storage_unavailable", "storage is unavailable")
    return api_error(500, "storage_error", "storage operation failed")


def register_scout_routes(app: FastAPI) -> None:
    base = "/api/v1/projects/{project_id}/scout"
    app.add_api_route(
        f"{base}/runs:run-now", run_scout_now, methods=["POST"], response_model=JobAccepted, status_code=202
    )
    app.add_api_route(f"{base}/runs", list_scout_runs, methods=["GET"], response_model=list[ScoutReport])
    app.add_api_route(f"{base}/runs/{{run_id}}", get_scout_run, methods=["GET"], response_model=RunDetail)
    app.add_api_route(f"{base}/proposals", list_scout_proposals, methods=["GET"], response_model=tuple[Proposal, ...])
    app.add_api_route(
        f"{base}/proposals/{{proposal_id}}/decision",
        decide_scout_proposal,
        methods=["POST"],
        response_model=Proposal,
    )
    app.add_api_route(
        f"{base}/proposals/{{proposal_id}}/decision",
        get_scout_proposal_decision,
        methods=["GET"],
        response_model=DecisionView,
    )
    app.add_api_route(
        f"{base}/proposals/{{proposal_id}}/catalogue-patch",
        get_scout_catalogue_patch,
        methods=["GET"],
        response_model=list[CataloguePatchOperation],
    )
