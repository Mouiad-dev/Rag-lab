"""Offline single-agent vs multi-agent comparison of cost-like measures (R36 vs R35). No quality claims.

The runners are plain callables, so this module imports no answering code. A runner takes one case and returns an
`AgentRun`. Wall time is measured with the injected `clock` (seconds), so tests get exact numbers.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from rag_foundry_evaluation.errors import EvaluationError

__all__ = ["AgentRun", "Comparison", "ComparisonRow", "ComparisonTotals", "compare_single_vs_multi"]


@dataclass(frozen=True)
class AgentRun:
    """What one runner reports for one case."""

    status: str
    calls: int
    input_tokens: int
    output_tokens: int
    fan_out: int = 1
    disagreements: int = 0


@dataclass(frozen=True)
class ComparisonRow:
    case_id: str
    mode: str  # "single" or "multi"
    status: str
    calls: int
    input_tokens: int
    output_tokens: int
    wall_ms: float
    fan_out: int
    disagreements: int


@dataclass(frozen=True)
class ComparisonTotals:
    cases: int
    calls: int
    input_tokens: int
    output_tokens: int
    wall_ms: float
    fan_out: int
    disagreements: int
    answered: int


@dataclass(frozen=True)
class Comparison:
    rows: tuple[ComparisonRow, ...]
    single: ComparisonTotals
    multi: ComparisonTotals


def _totals(rows: list[ComparisonRow]) -> ComparisonTotals:
    return ComparisonTotals(
        cases=len(rows),
        calls=sum(r.calls for r in rows),
        input_tokens=sum(r.input_tokens for r in rows),
        output_tokens=sum(r.output_tokens for r in rows),
        wall_ms=sum(r.wall_ms for r in rows),
        fan_out=sum(r.fan_out for r in rows),
        disagreements=sum(r.disagreements for r in rows),
        answered=sum(1 for r in rows if r.status == "answered"),
    )


def _measure(
    case_id: str, mode: str, runner: Callable[[Any], AgentRun], case: Any, clock: Callable[[], float]
) -> ComparisonRow:
    start = clock()
    run = runner(case)
    wall_ms = (clock() - start) * 1000.0
    if not isinstance(run, AgentRun):
        raise EvaluationError("invalid_agent_run")
    return ComparisonRow(
        case_id=case_id,
        mode=mode,
        status=run.status,
        calls=run.calls,
        input_tokens=run.input_tokens,
        output_tokens=run.output_tokens,
        wall_ms=wall_ms,
        fan_out=run.fan_out,
        disagreements=run.disagreements,
    )


def compare_single_vs_multi(
    cases: Sequence[Any],
    single: Callable[[Any], AgentRun],
    multi: Callable[[Any], AgentRun],
    *,
    clock: Callable[[], float],
    case_id: Callable[[Any], str] = str,
) -> Comparison:
    """Run each case through both callables (single first) and return per-case rows plus totals per mode."""
    rows: list[ComparisonRow] = []
    for case in cases:
        name = case_id(case)
        rows.append(_measure(name, "single", single, case, clock))
        rows.append(_measure(name, "multi", multi, case, clock))
    return Comparison(
        rows=tuple(rows),
        single=_totals([r for r in rows if r.mode == "single"]),
        multi=_totals([r for r in rows if r.mode == "multi"]),
    )
