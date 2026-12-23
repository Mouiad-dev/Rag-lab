# ruff: noqa: E501
"""User controls: project values with admin lock and version, and per-user overrides (ADR-0037).

Values are jsonb booleans or strings only; money stays a JSON string (exact), never a JSON number.
"""

from alembic import op

revision = "0026_controls"
down_revision = "0025_run_usage"
branch_labels = None
depends_on = None

_IDS = "'paid_models','max_cost_per_question_usd','max_cost_per_month_usd','send_file_text_online','web_fallback','keep_file_text_in_logs','always_cite','allow_dont_know','creativity','sources_to_read','search_by','check_again','look_again','max_wait','reuse_answers','piece_size','piece_overlap'"
_PROJECT_ONLY = "'max_cost_per_month_usd','keep_file_text_in_logs','piece_size','piece_overlap'"


def upgrade() -> None:
    op.execute(f"""CREATE TABLE project_controls (
        tenant_id uuid NOT NULL, project_id uuid NOT NULL, control_id varchar(48) NOT NULL,
        value jsonb NOT NULL, locked boolean NOT NULL DEFAULT false, version integer NOT NULL,
        updated_by varchar(128) NOT NULL, updated_at timestamptz NOT NULL,
        CONSTRAINT pk_project_controls PRIMARY KEY (tenant_id, project_id, control_id),
        CONSTRAINT fk_project_controls_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_project_controls_id CHECK (control_id IN ({_IDS})),
        CONSTRAINT ck_project_controls_value CHECK (jsonb_typeof(value) IN ('boolean','string')),
        CONSTRAINT ck_project_controls_version CHECK (version >= 1)
    )""")
    op.execute(f"""CREATE TABLE user_controls (
        tenant_id uuid NOT NULL, project_id uuid NOT NULL, actor varchar(128) NOT NULL,
        control_id varchar(48) NOT NULL, value jsonb NOT NULL, updated_at timestamptz NOT NULL,
        CONSTRAINT pk_user_controls PRIMARY KEY (tenant_id, project_id, actor, control_id),
        CONSTRAINT fk_user_controls_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_user_controls_id CHECK (control_id IN ({_IDS})),
        CONSTRAINT ck_user_controls_value CHECK (jsonb_typeof(value) IN ('boolean','string')),
        CONSTRAINT ck_user_controls_not_project_only CHECK (control_id NOT IN ({_PROJECT_ONLY}))
    )""")


def downgrade() -> None:
    op.execute("DROP TABLE user_controls")
    op.execute("DROP TABLE project_controls")
