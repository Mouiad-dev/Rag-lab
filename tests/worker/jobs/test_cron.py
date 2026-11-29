"""Table-driven checks for the supported five-field UTC cron subset."""

from datetime import UTC, datetime

import pytest
from rag_foundry_worker.jobs.cron import CronInvalid, next_after


@pytest.mark.parametrize(
    ("expr", "after", "expected"),
    [
        ("0 0 31 * *", datetime(2026, 1, 31, 0, 0, tzinfo=UTC), datetime(2026, 3, 31, 0, 0, tzinfo=UTC)),
        ("*/15 9-10/1 * * 1-5", datetime(2026, 1, 5, 9, 7, tzinfo=UTC), datetime(2026, 1, 5, 9, 15, tzinfo=UTC)),
        ("5/20 0 * * *", datetime(2026, 1, 1, 0, 6, tzinfo=UTC), datetime(2026, 1, 1, 0, 25, tzinfo=UTC)),
        ("0 0 29 2 *", datetime(2025, 3, 1, tzinfo=UTC), datetime(2028, 2, 29, 0, 0, tzinfo=UTC)),
        # Both day fields are restricted: Monday OR the first of the month.
        ("0 0 1 * 1", datetime(2026, 1, 6, tzinfo=UTC), datetime(2026, 1, 12, tzinfo=UTC)),
        ("0 0 * * 7", datetime(2026, 1, 4, 0, 0, tzinfo=UTC), datetime(2026, 1, 11, 0, 0, tzinfo=UTC)),
        # Real step ranges: Mon/Wed/Fri, and minutes 10, 30, 50.
        ("0 0 * * 1-5/2", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)),
        ("10-50/20 * * * *", datetime(2026, 1, 1, 0, 11, tzinfo=UTC), datetime(2026, 1, 1, 0, 30, tzinfo=UTC)),
        # A '*'-prefixed day field counts as unrestricted (Vixie): day 1 AND an even weekday.
        ("0 0 1 * */2", datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)),
    ],
)
def test_next_after(expr, after, expected):
    assert next_after(expr, after) == expected


@pytest.mark.parametrize(
    "expr", ["* * * *", "60 * * * *", "0 0 32 * *", "0 0 * JAN *", "*/0 * * * *", "0 0 31 2 *", "0 0 30 2 *"]
)
def test_invalid_cron(expr):
    with pytest.raises(CronInvalid):
        next_after(expr, datetime(2026, 1, 1, tzinfo=UTC))
