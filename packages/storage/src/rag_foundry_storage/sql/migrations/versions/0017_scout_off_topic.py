# ruff: noqa: E501
"""Scout finding outcome `off_topic`."""

from alembic import op

revision = "0017_scout_off_topic"
down_revision = "0016_scout"
branch_labels = None
depends_on = None

_OLD = "'new', 'duplicate', 'triaged', 'triage_invalid', 'not_triaged'"
_NEW = _OLD + ", 'off_topic'"


def _constraint(values: str) -> None:
    op.execute("ALTER TABLE scout_findings DROP CONSTRAINT ck_scout_findings_outcome")
    op.execute(f"ALTER TABLE scout_findings ADD CONSTRAINT ck_scout_findings_outcome CHECK (outcome IN ({values}))")


def upgrade() -> None:
    _constraint(_NEW)


def downgrade() -> None:
    found = op.get_bind().exec_driver_sql("SELECT 1 FROM scout_findings WHERE outcome = 'off_topic' LIMIT 1").first()
    if found is not None:
        raise RuntimeError("off_topic findings exist")
    _constraint(_OLD)
