"""One job schedule per (tenant, project, job type).

Upgrade deletes duplicate rows first, keeping the earliest next_fire_at, then the lowest schedule_id.
Downgrade only drops the index: deleted duplicates are not restored. A job type that needs several
schedules in one scope would need this index changed.
"""

from alembic import op

revision = "0022_job_schedule_unique"
down_revision = "0021_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""DELETE FROM job_schedules d USING (
        SELECT schedule_id, row_number() OVER (
            PARTITION BY tenant_id, project_id, job_type ORDER BY next_fire_at, schedule_id) AS rn
        FROM job_schedules) ranked
        WHERE d.schedule_id = ranked.schedule_id AND ranked.rn > 1""")
    op.execute("CREATE UNIQUE INDEX uq_job_schedules_scope_type ON job_schedules (tenant_id, project_id, job_type)")


def downgrade() -> None:
    op.execute("DROP INDEX uq_job_schedules_scope_type")
