"""One bounded scout run, persisted atomically through the ScoutStore port."""

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from decimal import Decimal

from pydantic import ValidationError
from rag_foundry_domain import Scope
from rag_foundry_providers.budget import RunBudget
from rag_foundry_providers.capabilities import Capability
from rag_foundry_providers.errors import BudgetExceededError, ProviderCallError
from rag_foundry_providers.ports import ChatModel, EmbeddingModel
from rag_foundry_techniques.catalogue import Catalogue

from rag_foundry_scout.config import ScoutConfig
from rag_foundry_scout.dedup import dedup
from rag_foundry_scout.models import Candidate, Finding, Proposal, ScoutReport, ScoutUsage
from rag_foundry_scout.ports import Fetcher, ScoutStore
from rag_foundry_scout.report import render_markdown
from rag_foundry_scout.triage import TriageInvalid, proposal_for, triage, triage_request


async def run_scout(
    scope: Scope,
    config: ScoutConfig,
    fetchers: Sequence[Fetcher],
    store: ScoutStore,
    catalogue: Catalogue,
    clock: Callable[[], datetime],
    *,
    chat: ChatModel | None = None,
    budget: RunBudget | None = None,
    embedder: EmbeddingModel | None = None,
    dry_run: bool,
    heartbeat: Callable[[], Awaitable[None]] | None = None,
    cancelled: asyncio.Event | None = None,
) -> ScoutReport:
    if chat is not None and chat.profile.declared(Capability.STRUCTURED_OUTPUT) is not True:
        raise ValueError("scout_model_lacks_structured_output")
    if chat is not None and budget is None:
        raise ValueError("scout_budget_required")
    started = clock()
    run_id = str(uuid.uuid4())
    await store.create_run(scope, run_id)
    max_fetch = config.budget.max_fetched_items
    max_triaged = config.budget.max_llm_triaged_items
    max_proposals = config.budget.max_proposals
    all_candidates: list[Candidate] = []
    error_codes: list[str] = []
    stop_reason = "completed"
    fetched_count = 0
    findings: list[Finding] = []
    proposals: list[Proposal] = []
    inputs = outputs = triaged_count = 0
    usage_usd = Decimal("0")
    near_dup = "skipped"
    run_budget = budget
    assert run_budget is not None or chat is None

    async def finish(stop: str) -> ScoutReport:
        spent = usage_usd
        if chat is not None and run_budget is not None:
            spent = run_budget.snapshot().spent_usd
        failed = stop == "failed"
        stored_proposals: tuple[Proposal, ...] = ()
        seen: dict[str, str] = {}
        if not dry_run and not failed:
            stored_proposals = tuple(proposals)
            seen = {
                key: finding.finding_id
                for finding in findings
                if finding.outcome in {"triaged", "not_triaged", "off_topic"}
                for key in finding.keys
            }
        counts = {
            "fetched": fetched_count,
            "findings": len(findings),
            "triaged": triaged_count,
            "proposals": len(proposals),
            "duplicates": sum(f.outcome == "duplicate" for f in findings),
            "off_topic": sum(f.outcome == "off_topic" for f in findings),
            "errors": len(error_codes),
            "near_dup_done": int(near_dup == "done"),
            "near_dup_skipped": int(near_dup == "skipped"),
            "keyword_digest": int(chat is None),
        }
        caps = {
            "max_usd_per_run": str(config.budget.max_usd_per_run),
            "max_input_tokens_per_run": config.budget.max_input_tokens_per_run,
            "max_output_tokens_per_run": config.budget.max_output_tokens_per_run,
            "max_fetched_items": max_fetch,
            "max_llm_triaged_items": max_triaged,
            "max_proposals": max_proposals,
        }
        report = ScoutReport(
            run_id=run_id,
            scope=scope,
            dry_run=dry_run,
            started_at=started,
            finished_at=clock(),
            stop_reason=stop,
            counts=counts,
            caps=caps,
            usage=ScoutUsage(input_tokens=inputs, output_tokens=outputs, usd=spent),
            findings=tuple(findings),
            proposals=() if failed else tuple(proposals),  # a failed run stores none, so the report lists none
        )
        await store.finish_run(scope, run_id, report, render_markdown(report), tuple(findings), stored_proposals, seen)
        return report

    try:
        for fetcher in fetchers:
            if cancelled is not None and cancelled.is_set():
                stop_reason = "cancelled"
                break
            if fetched_count >= max_fetch:
                stop_reason = "cap_fetched"
                break
            batch = await fetcher.fetch(
                started - timedelta(days=max(config.sources.arxiv.lookback_days, config.sources.github.lookback_days)),
                max_fetch - fetched_count,
            )
            error_codes.extend(batch.error_codes)
            room = max_fetch - fetched_count
            all_candidates.extend(batch.items[:room])
            fetched_count += min(len(batch.items), room)
            if heartbeat is not None:
                await heartbeat()
            if fetched_count >= max_fetch and len(batch.items) >= room:
                stop_reason = "cap_fetched"
                break
        unique_candidates = all_candidates[:max_fetch]
        dedup_result = await dedup(
            unique_candidates,
            catalogue,
            await store.seen_keys(scope),
            await store.rejected_keys(scope),
            scope=scope,
            run_id=run_id,
            dry_run=dry_run,
            embedder=embedder,
            threshold=float(config.dedup.near_duplicate_similarity),
        )
        findings = list(dedup_result.findings)
        near_dup = dedup_result.near_dup
        allowed = {name for name, _ in catalogue.allowed_plugin_kinds}
        for index, finding in enumerate(findings):
            if cancelled is not None and cancelled.is_set():
                stop_reason = "cancelled"
                break
            if finding.outcome == "duplicate":
                if heartbeat is not None:
                    await heartbeat()
                continue
            if chat is None:
                terms = {term.casefold() for term in (*config.sources.arxiv.query_terms, *config.sources.github.topics)}
                score = sum(
                    term in (finding.candidate.title + " " + finding.candidate.summary).casefold() for term in terms
                )
                findings[index] = finding.model_copy(update={"outcome": "not_triaged", "keyword_score": score})
                if heartbeat is not None:
                    await heartbeat()
                continue
            if triaged_count >= max_triaged:
                stop_reason = "cap_triaged"
                break
            if len(proposals) >= max_proposals:
                stop_reason = "cap_proposals"
                break
            request = triage_request(finding, catalogue)
            input_estimate = (
                sum(len(m.content.encode("utf-8")) for m in request.messages)
                + 64
                + len(json.dumps(request.response_schema, ensure_ascii=False, sort_keys=True).encode("utf-8"))
            )
            if inputs + input_estimate > config.budget.max_input_tokens_per_run:
                stop_reason = "cap_input_tokens"
                break
            if outputs + (request.max_output_tokens or 0) > config.budget.max_output_tokens_per_run:
                stop_reason = "cap_output_tokens"
                break
            triaged_count += 1
            try:
                result, chat_result = await triage(chat, finding, catalogue)
            except BudgetExceededError:
                stop_reason = "cap_usd"
                break
            except (ValidationError, ValueError, ProviderCallError) as exc:
                billed_usage = exc.usage if isinstance(exc, ProviderCallError | TriageInvalid) else None
                if billed_usage is not None:
                    inputs += billed_usage.input_tokens
                    outputs += billed_usage.output_tokens
                    usage_usd += billed_usage.estimated_cost_usd or Decimal("0")
                findings[index] = finding.model_copy(update={"outcome": "triage_invalid"})
                if heartbeat is not None:
                    await heartbeat()
                continue
            inputs += chat_result.usage.input_tokens
            outputs += chat_result.usage.output_tokens
            usage_usd += chat_result.usage.estimated_cost_usd or Decimal("0")
            if not result.relevant:
                findings[index] = finding.model_copy(update={"outcome": "off_topic"})
                if heartbeat is not None:
                    await heartbeat()
                continue
            findings[index] = finding.model_copy(update={"outcome": "triaged"})
            proposal = proposal_for(scope, findings[index], result)
            if (
                proposal.claims
                and all(claim.source_url == finding.candidate.source.url for claim in proposal.claims)
                and proposal.draft.category in allowed
            ):
                proposals.append(proposal)
            if heartbeat is not None:
                await heartbeat()
    except asyncio.CancelledError:
        # Task or job-engine cancellation is a BaseException: close the run as cancelled, keep partial results.
        await finish("cancelled")
        raise
    except Exception:
        await finish("failed")
        raise
    return await finish(stop_reason)
