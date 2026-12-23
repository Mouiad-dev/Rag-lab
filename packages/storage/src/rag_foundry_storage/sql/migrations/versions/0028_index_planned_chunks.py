"""Planned chunk count of an index version, so build progress has a true total (ADR-0037 D11)."""

from alembic import op

revision = "0028_index_planned_chunks"
down_revision = "0027_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Old rows stay NULL: their planned total was never recorded.
    op.execute("""ALTER TABLE index_versions ADD COLUMN planned_chunk_count integer,
        ADD CONSTRAINT ck_index_versions_planned_chunk_count
        CHECK (planned_chunk_count IS NULL OR planned_chunk_count >= 0)""")


def downgrade() -> None:
    op.execute("ALTER TABLE index_versions DROP COLUMN planned_chunk_count")
