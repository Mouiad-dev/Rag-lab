# ruff: noqa: E501
"""Durable scoped jobs, attempt events and schedules (ADR-0015)."""

from alembic import op

revision = "0015_jobs"
down_revision = "0014_response_cache"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE jobs (
        job_id uuid PRIMARY KEY,
        run_id varchar(64) NOT NULL UNIQUE,
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        job_type varchar(128) NOT NULL,
        payload_json text NOT NULL,
        status varchar(16) NOT NULL,
        attempt integer NOT NULL DEFAULT 0,
        max_attempts integer NOT NULL,
        retry_json text NOT NULL,
        idempotency_key varchar(200) NOT NULL,
        run_at timestamptz NOT NULL,
        lease_owner varchar(128),
        lease_expires_at timestamptz,
        cancel_requested boolean NOT NULL DEFAULT false,
        last_error_code varchar(64),
        engine_ref_json text,
        sandbox_ref_json text,
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL,
        CONSTRAINT fk_jobs_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT uq_jobs_idempotency UNIQUE (tenant_id, project_id, idempotency_key),
        CONSTRAINT ck_jobs_payload CHECK (char_length(payload_json) <= 65536),
        CONSTRAINT ck_jobs_status CHECK (status IN ('queued', 'running', 'retry_wait', 'succeeded', 'failed', 'cancelled')),
        CONSTRAINT ck_jobs_attempt CHECK (attempt >= 0 AND max_attempts BETWEEN 1 AND 10),
        CONSTRAINT ck_jobs_error_code CHECK (last_error_code IS NULL OR last_error_code ~ '^[a-z_]{1,64}$'),
        CONSTRAINT ck_jobs_lease CHECK ((status = 'running' AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)
            OR (status <> 'running' AND lease_owner IS NULL AND lease_expires_at IS NULL))
    )""")
    op.execute("CREATE INDEX ix_jobs_due ON jobs (status, run_at)")
    op.execute("CREATE INDEX ix_jobs_expired_lease ON jobs (status, lease_expires_at)")
    op.execute("""CREATE TABLE job_events (
        job_id uuid NOT NULL REFERENCES jobs (job_id) ON DELETE CASCADE,
        seq integer NOT NULL,
        at timestamptz NOT NULL,
        kind varchar(32) NOT NULL,
        attempt integer NOT NULL,
        code varchar(64),
        CONSTRAINT pk_job_events PRIMARY KEY (job_id, seq),
        CONSTRAINT ck_job_events_kind CHECK (kind IN ('queued', 'claimed', 'heartbeat', 'retry', 'finished', 'cancelled', 'lease_expired')),
        CONSTRAINT ck_job_events_code CHECK (code IS NULL OR code ~ '^[a-z_]{1,64}$')
    )""")
    op.execute("""CREATE FUNCTION reject_job_event_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'job events are append-only' USING ERRCODE = 'integrity_constraint_violation';
    END $$""")
    op.execute("""CREATE TRIGGER job_events_append_only BEFORE UPDATE OR DELETE ON job_events
        FOR EACH ROW EXECUTE FUNCTION reject_job_event_mutation()""")
    op.execute("""CREATE TABLE job_schedules (
        schedule_id uuid PRIMARY KEY,
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        job_type varchar(128) NOT NULL,
        cron varchar(200) NOT NULL,
        payload_json text NOT NULL,
        next_fire_at timestamptz NOT NULL,
        enabled boolean NOT NULL DEFAULT true,
        last_fired_at timestamptz,
        CONSTRAINT fk_job_schedules_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_job_schedules_payload CHECK (char_length(payload_json) <= 65536)
    )""")
    op.execute("CREATE INDEX ix_job_schedules_due ON job_schedules (tenant_id, project_id, enabled, next_fire_at)")


def downgrade() -> None:
    op.execute("DROP INDEX ix_job_schedules_due")
    op.execute("DROP TABLE job_schedules")
    op.execute("DROP TRIGGER job_events_append_only ON job_events")
    op.execute("DROP TABLE job_events")
    op.execute("DROP FUNCTION reject_job_event_mutation()")
    op.execute("DROP INDEX ix_jobs_expired_lease")
    op.execute("DROP INDEX ix_jobs_due")
    op.execute("DROP TABLE jobs")
