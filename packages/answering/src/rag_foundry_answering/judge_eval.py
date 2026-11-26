"""Judge confusion counts for the R30 claim judge (measures false positives; it does not calibrate the judge)."""

from collections.abc import Sequence
from typing import Any


def judge_confusion(cases: Sequence[tuple[bool, bool]]) -> dict[str, Any]:
    """Each case is (gold supported, judge supported).

    A false positive is a claim the judge accepted although the gold label says unsupported.
    `false_positive_rate = fp / (fp + tn)`, or None when there is no gold-unsupported case.
    """
    tp = fp = tn = fn = 0
    for gold, judged in cases:
        if gold and judged:
            tp += 1
        elif not gold and judged:
            fp += 1
        elif not gold and not judged:
            tn += 1
        else:
            fn += 1
    denominator = fp + tn
    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "false_positive_rate": (fp / denominator) if denominator else None,
    }
