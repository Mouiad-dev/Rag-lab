# ruff: noqa: E501
"""Scoped Scout run and proposal persistence."""

from alembic import op

revision = "0016_scout"
down_revision = "0015_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE scout_runs (
        run_id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
        dry_run boolean NOT NULL, status varchar(16) NOT NULL, stop_reason varchar(64) NOT NULL,
        started_at timestamptz NOT NULL, finished_at timestamptz, counts_json jsonb,
        usage_json jsonb, report_json jsonb, report_md text,
        CONSTRAINT uq_scout_runs_scope UNIQUE (tenant_id, project_id, run_id),
        CONSTRAINT fk_scout_runs_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_scout_runs_status CHECK (status IN ('running', 'finished', 'failed')),
        CONSTRAINT ck_scout_runs_stop_reason CHECK (stop_reason ~ '^[a-z_]{1,64}$'),
        CONSTRAINT ck_scout_runs_report_json CHECK (report_json IS NULL OR octet_length(report_json::text) <= 1048576),
        CONSTRAINT ck_scout_runs_report_md CHECK (report_md IS NULL OR octet_length(report_md) <= 1048576)
    )""")
    op.execute("""CREATE TABLE scout_findings (
        finding_id varchar(128) PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
        run_id uuid NOT NULL, dry_run boolean NOT NULL, source_url varchar(2048) NOT NULL,
        retrieved_at timestamptz NOT NULL, source_kind varchar(32) NOT NULL, title varchar(300) NOT NULL,
        outcome varchar(32) NOT NULL, near_duplicate boolean NOT NULL, nearest_ids jsonb NOT NULL DEFAULT '[]',
        finding_keys jsonb NOT NULL DEFAULT '[]', duplicate_of varchar(128),
        CONSTRAINT uq_scout_findings_scope UNIQUE (tenant_id, project_id, finding_id),
        CONSTRAINT fk_scout_findings_run FOREIGN KEY (tenant_id, project_id, run_id)
            REFERENCES scout_runs (tenant_id, project_id, run_id) ON DELETE CASCADE,
        CONSTRAINT ck_scout_findings_outcome CHECK (outcome IN ('new', 'duplicate', 'triaged', 'triage_invalid', 'not_triaged'))
    )""")
    op.execute("""CREATE TABLE scout_proposals (
        proposal_id varchar(15) PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
        run_id uuid NOT NULL, finding_id varchar(128) NOT NULL UNIQUE, status varchar(16) NOT NULL,
        entry_json jsonb NOT NULL, claims_json jsonb NOT NULL, created_at timestamptz NOT NULL,
        decided_at timestamptz, decided_by varchar(128), decision_reason varchar(1000),
        CONSTRAINT uq_scout_proposals_scope UNIQUE (tenant_id, project_id, proposal_id),
        CONSTRAINT fk_scout_proposals_run FOREIGN KEY (tenant_id, project_id, run_id)
            REFERENCES scout_runs (tenant_id, project_id, run_id) ON DELETE CASCADE,
        CONSTRAINT fk_scout_proposals_finding FOREIGN KEY (tenant_id, project_id, finding_id)
            REFERENCES scout_findings (tenant_id, project_id, finding_id),
        CONSTRAINT ck_scout_proposals_id CHECK (proposal_id ~ '^SP-[0-9a-f]{12}$'),
        CONSTRAINT ck_scout_proposals_status CHECK (status IN ('proposed', 'accepted', 'rejected', 'deferred')),
        CONSTRAINT ck_scout_proposals_decision_reason CHECK (decision_reason IS NULL OR char_length(decision_reason) <= 1000),
        CONSTRAINT ck_scout_proposals_actor CHECK (decided_by IS NULL OR char_length(decided_by) <= 128)
    )""")
    op.execute("""CREATE TABLE scout_seen_keys (
        tenant_id uuid NOT NULL, project_id uuid NOT NULL, key varchar(2048) NOT NULL,
        finding_id varchar(128) NOT NULL, seen boolean NOT NULL DEFAULT true,
        rejected boolean NOT NULL DEFAULT false, rejected_by varchar(15),
        CONSTRAINT pk_scout_seen_keys PRIMARY KEY (tenant_id, project_id, key),
        CONSTRAINT fk_scout_seen_keys_finding FOREIGN KEY (tenant_id, project_id, finding_id)
            REFERENCES scout_findings (tenant_id, project_id, finding_id) ON DELETE CASCADE,
        CONSTRAINT fk_scout_seen_keys_proposal FOREIGN KEY (tenant_id, project_id, rejected_by)
            REFERENCES scout_proposals (tenant_id, project_id, proposal_id)
    )""")


def downgrade() -> None:
    op.execute("DROP TABLE scout_seen_keys")
    op.execute("DROP TABLE scout_proposals")
    op.execute("DROP TABLE scout_findings")
    op.execute("DROP TABLE scout_runs")
