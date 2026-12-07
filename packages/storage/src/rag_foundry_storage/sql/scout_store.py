"""Async ScoutStore adapter backed by the SQL storage unit of work (one short transaction per call)."""

from __future__ import annotations

import functools
import json
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from rag_foundry_domain import Scope
from rag_foundry_scout.models import DecisionAudit, Proposal, ScoutReport, ScoutUsage
from rag_foundry_scout.ports import DecideOutcome, ProposalStatus, RunStatus, ScoutStoreError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from rag_foundry_storage.sql.database import Database


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _scope(scope: Scope) -> dict[str, str]:
    return {"t": scope.tenant_id, "p": scope.project_id}


def _report_from(value: Any) -> ScoutReport:
    # Strict models accept JSON-typed input (ISO strings, arrays) only through the JSON validator.
    return ScoutReport.model_validate_json(value if isinstance(value, str) else json.dumps(value))


def _failure_status(stop_reason: str) -> str:
    return "failed" if stop_reason == "failed" else "finished"


def _guarded(method):
    """Map driver and data errors to stable store codes; never expose driver text or parameters."""

    @functools.wraps(method)
    async def wrapper(*args, **kwargs):
        try:
            return await method(*args, **kwargs)
        except ScoutStoreError:
            raise
        except (OperationalError, InterfaceError):
            raise ScoutStoreError("scout_store_unavailable") from None
        except (DBAPIError, ValidationError, json.JSONDecodeError):
            raise ScoutStoreError("scout_store_invalid") from None

    return wrapper


class SqlScoutStore:
    """Implements the async ScoutStore port; each call opens its own unit of work and short transaction."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @_guarded
    async def create_run(self, scope: Scope, run_id: str) -> None:
        async def work():
            async with self._db.uow(read_only=False) as uow:
                await uow.session.execute(
                    text("""INSERT INTO scout_runs
                        (run_id, tenant_id, project_id, dry_run, status, stop_reason, started_at)
                        VALUES (:id, :t, :p, false, 'running', 'running', now())"""),
                    {"id": run_id, **_scope(scope)},
                )
                await uow.commit()

        await work()

    @_guarded
    async def run_status(self, scope: Scope, run_id: str) -> tuple[RunStatus, ScoutUsage | None]:
        async def work():
            async with self._db.uow(read_only=True) as uow:
                result = await uow.session.execute(
                    text("""SELECT status, usage_json FROM scout_runs
                        WHERE run_id=:id AND tenant_id=:t AND project_id=:p"""),
                    {"id": run_id, **_scope(scope)},
                )
                row = result.mappings().first()
                if row is None:
                    return "missing", None
                raw = row["usage_json"]
                usage = None
                if raw is not None:
                    data = json.loads(raw) if isinstance(raw, str) else dict(raw)
                    data.pop("writer", None)  # attempt tag of a checkpoint, not part of the usage record
                    usage = ScoutUsage.model_validate_json(json.dumps(data))
                state = {"running": "running", "failed": "failed"}.get(row["status"], "finished")
                return state, usage

        return await work()

    @_guarded
    async def reopen_failed_run(self, scope: Scope, run_id: str) -> bool:
        async def work():
            async with self._db.uow(read_only=False) as uow:
                session = uow.session
                result = await session.execute(
                    text("""SELECT status FROM scout_runs
                        WHERE run_id=:id AND tenant_id=:t AND project_id=:p FOR UPDATE"""),
                    {"id": run_id, **_scope(scope)},
                )
                row = result.mappings().first()
                if row is None or row["status"] != "failed":
                    return False
                await session.execute(
                    text("DELETE FROM scout_findings WHERE run_id=:id AND tenant_id=:t AND project_id=:p"),
                    {"id": run_id, **_scope(scope)},
                )
                await session.execute(
                    text("""UPDATE scout_runs SET status='running', stop_reason='running', finished_at=NULL,
                        counts_json=NULL, report_json=NULL, report_md=NULL
                        WHERE run_id=:id AND tenant_id=:t AND project_id=:p"""),
                    {"id": run_id, **_scope(scope)},
                )
                await uow.commit()
                return True

        return await work()

    @_guarded
    async def checkpoint_usage(
        self,
        scope: Scope,
        run_id: str,
        usage: ScoutUsage,
        *,
        replaces: Decimal | None = None,
        writer: str | None = None,
    ) -> None:
        async def work():
            async with self._db.uow(read_only=False) as uow:
                await uow.session.execute(
                    text("""UPDATE scout_runs SET usage_json=CAST(:usage AS jsonb)
                        WHERE run_id=:id AND tenant_id=:t AND project_id=:p AND status='running'
                        AND (COALESCE((usage_json->>'usd')::numeric, 0) <= CAST(:usd AS numeric)
                             OR ((usage_json->>'usd')::numeric = CAST(:replaces AS numeric)
                                 AND usage_json->>'writer' = CAST(:writer AS text)))"""),
                    {
                        "usd": usage.usd,
                        "replaces": replaces,
                        "writer": writer,
                        "usage": _json(
                            {**usage.model_dump(mode="json"), **({} if writer is None else {"writer": writer})}
                        ),
                        "id": run_id,
                        **_scope(scope),
                    },
                )
                await uow.commit()

        await work()

    @_guarded
    async def finish_run(self, scope, run_id, report, markdown, findings, proposals, seen_keys) -> None:
        if report.scope != scope or report.run_id != run_id:
            raise ValueError("report scope and run_id must match finish_run")
        if any(item.scope != scope for item in (*findings, *proposals)):
            raise ValueError("all run items must match scope")

        async def work():
            async with self._db.uow(read_only=False) as uow:
                session = uow.session
                result = await session.execute(
                    text("""SELECT dry_run, status FROM scout_runs
                        WHERE run_id=:id AND tenant_id=:t AND project_id=:p FOR UPDATE"""),
                    {"id": run_id, **_scope(scope)},
                )
                row = result.mappings().first()
                if any(item.dry_run != report.dry_run for item in findings):
                    raise ScoutStoreError("dry_run_mismatch")
                if report.dry_run and (proposals or seen_keys):
                    raise ValueError("dry runs cannot persist proposals or seen keys")
                if row is None:
                    raise ScoutStoreError("run_not_found")
                if row["status"] != "running":
                    raise ScoutStoreError("run_already_finished")
                packed = report.model_dump(mode="json")
                await session.execute(
                    text("""UPDATE scout_runs SET dry_run=:dry, status=:status, stop_reason=:stop,
                        finished_at=:finished, counts_json=CAST(:counts AS jsonb), usage_json=CAST(:usage AS jsonb),
                        report_json=CAST(:report AS jsonb), report_md=:markdown
                        WHERE run_id=:id AND tenant_id=:t AND project_id=:p"""),
                    {
                        "dry": report.dry_run,
                        "status": _failure_status(report.stop_reason),
                        "stop": report.stop_reason,
                        "finished": report.finished_at,
                        "counts": _json(report.counts),
                        "usage": _json(report.usage.model_dump(mode="json")),
                        "report": _json(packed),
                        "markdown": markdown,
                        "id": run_id,
                        **_scope(scope),
                    },
                )
                for finding in findings:
                    item = finding.candidate
                    await session.execute(
                        text("""INSERT INTO scout_findings
                            (finding_id, tenant_id, project_id, run_id, dry_run, source_url, retrieved_at,
                             source_kind, title, outcome, near_duplicate, nearest_ids, finding_keys, duplicate_of)
                            VALUES (:fid, :t, :p, :run, :dry, :url, :retrieved, :kind, :title, :outcome,
                                    :near, CAST(:nearest AS jsonb), CAST(:keys AS jsonb), :duplicate)"""),
                        {
                            "fid": finding.finding_id,
                            **_scope(scope),
                            "run": run_id,
                            "dry": finding.dry_run,
                            "url": item.source.url,
                            "retrieved": item.source.retrieved_at,
                            "kind": item.source.kind,
                            "title": item.title,
                            "outcome": finding.outcome,
                            "near": finding.near_duplicate,
                            "nearest": _json(finding.nearest_ids),
                            "keys": _json(finding.keys),
                            "duplicate": finding.duplicate_of,
                        },
                    )
                for proposal in proposals:
                    await session.execute(
                        text("""INSERT INTO scout_proposals
                            (proposal_id, tenant_id, project_id, run_id, finding_id, status, entry_json,
                             claims_json, created_at)
                            VALUES (:pid, :t, :p, :run, :fid, :status, CAST(:entry AS jsonb),
                                    CAST(:claims AS jsonb), :created)"""),
                        {
                            "pid": proposal.proposal_id,
                            **_scope(scope),
                            "run": run_id,
                            "fid": proposal.finding_id,
                            "status": proposal.status,
                            "entry": _json({"draft": proposal.draft.model_dump(mode="json"), "keys": proposal.keys}),
                            "claims": _json([claim.model_dump(mode="json") for claim in proposal.claims]),
                            "created": report.finished_at,
                        },
                    )
                if seen_keys:
                    await session.execute(
                        text("""INSERT INTO scout_seen_keys (tenant_id, project_id, key, finding_id)
                            SELECT :t, :p, item.key, item.finding_id
                            FROM jsonb_each_text(CAST(:keys AS jsonb)) AS item(key, finding_id)
                            JOIN scout_findings f ON f.finding_id=item.finding_id AND f.tenant_id=:t AND f.project_id=:p
                            WHERE f.dry_run=false
                            ON CONFLICT (tenant_id, project_id, key) DO UPDATE
                            SET seen=true, finding_id=EXCLUDED.finding_id
                            WHERE NOT scout_seen_keys.seen"""),
                        {**_scope(scope), "keys": _json(seen_keys)},
                    )
                await uow.commit()

        await work()

    @_guarded
    async def seen_keys(self, scope: Scope) -> Mapping[str, str]:
        return await self._keys(scope, False)

    @_guarded
    async def rejected_keys(self, scope: Scope) -> Mapping[str, str]:
        return await self._keys(scope, True)

    async def _keys(self, scope: Scope, rejected: bool) -> Mapping[str, str]:
        async def work():
            async with self._db.uow(read_only=True) as uow:
                if rejected:
                    result = await uow.session.execute(
                        text("""SELECT k.key, k.rejected_by AS finding_id
                        FROM scout_seen_keys k WHERE k.tenant_id=:t AND k.project_id=:p AND k.rejected=true
                        ORDER BY k.key"""),
                        _scope(scope),
                    )
                else:
                    result = await uow.session.execute(
                        text("""SELECT k.key, k.finding_id FROM scout_seen_keys k
                        JOIN scout_findings f USING (tenant_id, project_id, finding_id)
                        WHERE k.tenant_id=:t AND k.project_id=:p AND f.dry_run=false AND k.seen=true
                        ORDER BY k.key"""),
                        _scope(scope),
                    )
                return {row["key"]: row["finding_id"] for row in result.mappings().all()}

        return await work()

    @_guarded
    async def list_runs(self, scope: Scope) -> tuple[ScoutReport, ...]:
        async def work():
            async with self._db.uow(read_only=True) as uow:
                result = await uow.session.execute(
                    text("""SELECT report_json FROM scout_runs
                    WHERE tenant_id=:t AND project_id=:p AND report_json IS NOT NULL ORDER BY started_at, run_id"""),
                    _scope(scope),
                )
                return tuple(_report_from(row["report_json"]) for row in result.mappings().all())

        return await work()

    @_guarded
    async def get_run(self, scope: Scope, run_id: str) -> ScoutReport | None:
        async def work():
            async with self._db.uow(read_only=True) as uow:
                result = await uow.session.execute(
                    text("""SELECT report_json FROM scout_runs
                    WHERE run_id=:id AND tenant_id=:t AND project_id=:p"""),
                    {"id": run_id, **_scope(scope)},
                )
                row = result.mappings().first()
                return None if row is None or row["report_json"] is None else _report_from(row["report_json"])

        return await work()

    @_guarded
    async def get_run_markdown(self, scope: Scope, run_id: str) -> str | None:
        async def work():
            async with self._db.uow(read_only=True) as uow:
                result = await uow.session.execute(
                    text("""SELECT report_md FROM scout_runs
                    WHERE run_id=:id AND tenant_id=:t AND project_id=:p"""),
                    {"id": run_id, **_scope(scope)},
                )
                row = result.mappings().first()
                return None if row is None else row["report_md"]

        return await work()

    @_guarded
    async def list_proposals(self, scope: Scope, status: str | None = None) -> tuple[Proposal, ...]:
        async def work():
            async with self._db.uow(read_only=True) as uow:
                result = await uow.session.execute(
                    text("""SELECT p.*, f.finding_id FROM scout_proposals p
                    JOIN scout_findings f USING (tenant_id, project_id, finding_id)
                    WHERE p.tenant_id=:t AND p.project_id=:p
                    AND (CAST(:status AS text) IS NULL OR p.status=CAST(:status AS text))
                    ORDER BY p.created_at, p.proposal_id"""),
                    {**_scope(scope), "status": status},
                )
                proposals = []
                for row in result.mappings().all():
                    entry = row["entry_json"]
                    claims = row["claims_json"]
                    if isinstance(entry, str):
                        entry = json.loads(entry)
                    if isinstance(claims, str):
                        claims = json.loads(claims)
                    proposals.append(
                        Proposal.model_validate_json(
                            json.dumps(
                                {
                                    "proposal_id": row["proposal_id"],
                                    "scope": {"tenant_id": scope.tenant_id, "project_id": scope.project_id},
                                    "finding_id": row["finding_id"],
                                    "status": row["status"],
                                    "draft": entry["draft"],
                                    "claims": claims,
                                    "keys": entry.get("keys", []),
                                }
                            )
                        )
                    )
                return tuple(proposals)

        return await work()

    @_guarded
    async def decide(
        self,
        scope: Scope,
        proposal_id: str,
        decision: str,
        reason: str | None,
        actor: str,
        now: datetime,
        *,
        expected_status: ProposalStatus | None = None,
    ) -> DecideOutcome:
        if decision not in {"accepted", "rejected", "deferred"}:
            raise ValueError("decision must be accepted, rejected or deferred")
        if decision == "rejected" and not (reason and reason.strip()):
            raise ValueError("rejecting a proposal requires a reason")

        async def work():
            async with self._db.uow(read_only=False) as uow:
                session = uow.session
                result = await session.execute(
                    text("""SELECT status FROM scout_proposals
                    WHERE proposal_id=:id AND tenant_id=:t AND project_id=:p FOR UPDATE"""),
                    {"id": proposal_id, **_scope(scope)},
                )
                row = result.mappings().first()
                if row is None:
                    return DecideOutcome.NOT_FOUND
                observed = row["status"]
                if observed in {"accepted", "rejected"}:
                    return DecideOutcome.ALREADY_DECIDED
                if expected_status is not None and observed != expected_status:
                    return DecideOutcome.LOST_RACE
                updated = await session.execute(
                    text("""UPDATE scout_proposals SET status=:decision,
                    decided_at=:now, decided_by=:actor, decision_reason=:reason
                    WHERE proposal_id=:id AND tenant_id=:t AND project_id=:p
                    AND status IN ('proposed', 'deferred') AND status=:observed
                    RETURNING finding_id"""),
                    {
                        "decision": decision,
                        "now": now,
                        "actor": actor,
                        "reason": reason,
                        "id": proposal_id,
                        **_scope(scope),
                        "observed": observed,
                    },
                )
                updated_row = updated.mappings().first()
                if updated_row is None:
                    return DecideOutcome.LOST_RACE
                if decision == "rejected":
                    keys_result = await session.execute(
                        text("""SELECT entry_json FROM scout_proposals
                        WHERE proposal_id=:id AND tenant_id=:t AND project_id=:p"""),
                        {"id": proposal_id, **_scope(scope)},
                    )
                    entry = keys_result.mappings().one()["entry_json"]
                    if isinstance(entry, str):
                        entry = json.loads(entry)
                    for key in entry.get("keys", ()):
                        await session.execute(
                            text("""INSERT INTO scout_seen_keys
                            (tenant_id, project_id, key, finding_id, seen, rejected, rejected_by)
                            VALUES (:t, :p, :key, :fid, false, true, :pid)
                            ON CONFLICT (tenant_id, project_id, key) DO UPDATE SET rejected=true, rejected_by=:pid"""),
                            {**_scope(scope), "key": key, "fid": updated_row["finding_id"], "pid": proposal_id},
                        )
                await uow.commit()
                return DecideOutcome.OK

        return await work()

    @_guarded
    async def decision_audit(self, scope: Scope, proposal_id: str) -> DecisionAudit | None:
        async def work():
            async with self._db.uow(read_only=True) as uow:
                result = await uow.session.execute(
                    text("""SELECT status, decided_at, decided_by, decision_reason
                    FROM scout_proposals WHERE proposal_id=:id AND tenant_id=:t AND project_id=:p
                    AND decided_at IS NOT NULL"""),
                    {"id": proposal_id, **_scope(scope)},
                )
                row = result.mappings().first()
                if row is None:
                    return None
                return DecisionAudit(
                    proposal_id=proposal_id,
                    decision=row["status"],
                    actor=row["decided_by"],
                    reason=row["decision_reason"],
                    decided_at=row["decided_at"],
                )

        return await work()
