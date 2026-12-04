"""Cited JSON and Markdown report rendering."""

import json
import re

from rag_foundry_scout.models import Proposal, ScoutReport


def escape(value: str) -> str:
    value = re.sub(r"([\\<>\[\]()`*_|!&])", r"\\\1", value)
    value = value.replace("\r", " ").replace("\n", " ")
    return re.sub(r"^(\s*)#", r"\1\\#", value)


def render_json(report: ScoutReport) -> str:
    return report.model_dump_json(indent=2)


def render_markdown(report: ScoutReport) -> str:
    lines = [
        f"# Scout report {escape(report.run_id)}",
        "",
        f"Stop: `{report.stop_reason}`",
        *(["Mode: keyword digest (no model, no proposals)"] if report.counts.get("keyword_digest") else []),
        f"Counts: `{json.dumps(report.counts, sort_keys=True)}`",
        f"Caps: `{json.dumps(report.caps, sort_keys=True)}`",
        (
            f"Usage: {report.usage.input_tokens} input tokens, "
            f"{report.usage.output_tokens} output tokens, ${report.usage.usd}"
        ),
        "",
    ]
    for finding in report.findings:
        candidate = finding.candidate
        lines.append(
            f"- **{escape(candidate.title)}** | {escape(candidate.source.url)} "
            f"(retrieved {candidate.source.retrieved_at.date().isoformat()}); "
            f"{finding.outcome}; keyword score {finding.keyword_score}"
        )
    for proposal in report.proposals:
        lines.append(
            f"- Proposal **{escape(proposal.draft.name)}** ({escape(proposal.draft.category)}) | "
            f"{escape(proposal.draft.primary_source or '')} (retrieved {proposal.draft.date_added}); "
            f"{escape(proposal.draft.mechanism)}; {escape(proposal.draft.requirements_note)}"
        )
        for claim in proposal.claims:
            lines.append(
                f"  - Claim: {escape(claim.text)} | {escape(claim.source_url)} (retrieved {proposal.draft.date_added})"
            )
    return "\n".join(lines) + "\n"


def proposal_citation(proposal: Proposal) -> str:
    return proposal.claims[0].source_url
