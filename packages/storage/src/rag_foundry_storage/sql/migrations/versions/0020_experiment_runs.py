# ruff: noqa: E501
"""Stored experiment runs (P9.5)."""

from alembic import op

revision = "0020_experiment_runs"
down_revision = "0019_run_events_and_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # results_json is text, not jsonb, so stored bytes and the results hash stay stable.
    op.execute("""CREATE TABLE experiment_runs (
        id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
        run_id varchar(21) NOT NULL, dataset_id varchar(128) NOT NULL, dataset_version varchar(64) NOT NULL,
        code_version varchar(80) NOT NULL, techniques_json text NOT NULL, splits_json text NOT NULL,
        results_json text NOT NULL, results_sha256 char(64) NOT NULL, recorded_by varchar(128) NOT NULL,
        recorded_at timestamptz NOT NULL,
        CONSTRAINT fk_experiment_runs_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_experiment_runs_run_id CHECK (run_id ~ '^run-[0-9a-f]{16}$'),
        CONSTRAINT ck_experiment_runs_results_size CHECK (octet_length(results_json) <= 4194304),
        CONSTRAINT ck_experiment_runs_sha CHECK (results_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT uq_experiment_runs_results UNIQUE (tenant_id, project_id, results_sha256)
    )""")
    op.execute(
        "CREATE INDEX ix_experiment_runs_scope_recorded ON experiment_runs "
        "(tenant_id, project_id, recorded_at DESC, id DESC)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE experiment_runs")
