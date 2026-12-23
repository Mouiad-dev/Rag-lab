# ruff: noqa: E501
"""Per-run usage and cost records (ADR-0036).

Money columns are exact numeric (no scale, no float). Question previews are capped at 160 characters.
"""

from alembic import op

revision = "0025_run_usage"
down_revision = "0024_users_and_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE run_usage_runs (
        tenant_id uuid NOT NULL, project_id uuid NOT NULL, run_id varchar(64) NOT NULL,
        actor varchar(128) NOT NULL, technique_id char(3) NOT NULL, status varchar(16) NOT NULL,
        question_preview varchar(160) NOT NULL DEFAULT '', estimated_max_usd numeric, cost_usd numeric,
        created_at timestamptz NOT NULL,
        CONSTRAINT pk_run_usage_runs PRIMARY KEY (tenant_id, project_id, run_id),
        CONSTRAINT fk_run_usage_runs_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_run_usage_runs_status CHECK (status IN ('answered','abstained','ungrounded','failed','cancelled')),
        CONSTRAINT ck_run_usage_runs_technique CHECK (technique_id ~ '^[A-Z][0-9]{2}$'),
        CONSTRAINT ck_run_usage_runs_cost CHECK (cost_usd IS NULL OR cost_usd >= 0),
        CONSTRAINT ck_run_usage_runs_estimated CHECK (estimated_max_usd IS NULL OR estimated_max_usd >= 0)
    )""")
    op.execute(
        "CREATE INDEX ix_run_usage_runs_scope_created ON run_usage_runs (tenant_id, project_id, created_at DESC, run_id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_run_usage_runs_scope_actor_created ON run_usage_runs (tenant_id, project_id, actor, created_at DESC)"
    )
    op.execute("CREATE INDEX ix_run_usage_runs_created ON run_usage_runs (created_at)")
    op.execute("""CREATE TABLE run_usage (
        tenant_id uuid NOT NULL, project_id uuid NOT NULL, run_id varchar(64) NOT NULL,
        step varchar(32) NOT NULL, provider varchar(64), model_profile_id varchar(128), local boolean,
        input_tokens bigint NOT NULL, output_tokens bigint NOT NULL, cached_tokens bigint NOT NULL,
        cost_usd numeric, estimated_max_usd numeric, ordinal smallint NOT NULL, created_at timestamptz NOT NULL,
        CONSTRAINT pk_run_usage PRIMARY KEY (tenant_id, project_id, run_id, step),
        CONSTRAINT fk_run_usage_run FOREIGN KEY (tenant_id, project_id, run_id)
            REFERENCES run_usage_runs (tenant_id, project_id, run_id) ON DELETE CASCADE,
        CONSTRAINT ck_run_usage_step CHECK (step IN ('understanding','retrieving','picking','generating','checking_citations','other')),
        CONSTRAINT ck_run_usage_input_tokens CHECK (input_tokens >= 0),
        CONSTRAINT ck_run_usage_output_tokens CHECK (output_tokens >= 0),
        CONSTRAINT ck_run_usage_cached_tokens CHECK (cached_tokens >= 0),
        CONSTRAINT ck_run_usage_cost CHECK (cost_usd IS NULL OR cost_usd >= 0),
        CONSTRAINT ck_run_usage_estimated CHECK (estimated_max_usd IS NULL OR estimated_max_usd >= 0)
    )""")


def downgrade() -> None:
    op.execute("DROP TABLE run_usage")
    op.execute("DROP TABLE run_usage_runs")
