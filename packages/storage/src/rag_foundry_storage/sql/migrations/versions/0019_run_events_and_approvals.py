# ruff: noqa: E501
"""Run event log and approval requests (ADR-0029)."""

from alembic import op

revision = "0019_run_events_and_approvals"
down_revision = "0018_saved_pipelines"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # data_json and args_json are text, not jsonb, so stored bytes and hashes stay stable.
    op.execute("""CREATE TABLE run_events (
        tenant_id uuid NOT NULL, project_id uuid NOT NULL, run_id varchar(64) NOT NULL, seq integer NOT NULL,
        type varchar(32) NOT NULL, at timestamptz NOT NULL, data_json text NOT NULL,
        CONSTRAINT pk_run_events PRIMARY KEY (tenant_id, project_id, run_id, seq),
        CONSTRAINT fk_run_events_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_run_events_seq CHECK (seq >= 1),
        CONSTRAINT ck_run_events_size CHECK (octet_length(data_json) <= 262144)
    )""")
    op.execute("""CREATE TABLE approval_requests (
        id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
        source_id varchar(64) NOT NULL, tool varchar(128) NOT NULL, args_json text NOT NULL,
        args_sha256 char(64) NOT NULL, call_actor varchar(128) NOT NULL, run_id varchar(64),
        requested_at timestamptz NOT NULL, expires_at timestamptz NOT NULL, status varchar(16) NOT NULL,
        decided_by varchar(128), decided_at timestamptz,
        CONSTRAINT fk_approval_requests_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_approval_requests_args_size CHECK (octet_length(args_json) <= 16384),
        CONSTRAINT ck_approval_requests_sha CHECK (args_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_approval_requests_expiry CHECK (expires_at > requested_at),
        CONSTRAINT ck_approval_requests_status CHECK (status IN ('pending','approved','rejected')),
        CONSTRAINT ck_approval_requests_decided_by CHECK ((status = 'pending') = (decided_by IS NULL)),
        CONSTRAINT ck_approval_requests_decided_at CHECK ((status = 'pending') = (decided_at IS NULL))
    )""")
    op.execute(
        "CREATE INDEX ix_approval_requests_scope_requested ON approval_requests (tenant_id, project_id, requested_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_approval_requests_binding ON approval_requests "
        "(tenant_id, project_id, source_id, tool, args_sha256, call_actor, requested_at DESC)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE approval_requests")
    op.execute("DROP TABLE run_events")
