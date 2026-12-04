# ruff: noqa: E501
"""Saved retrieval pipelines with immutable revisions (ADR-0028)."""

from alembic import op

revision = "0018_saved_pipelines"
down_revision = "0017_scout_off_topic"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE saved_pipelines (
        id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
        name varchar(100) NOT NULL, description varchar(500) NOT NULL, latest_revision integer NOT NULL,
        created_by varchar(128) NOT NULL, created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
        deleted_at timestamptz,
        CONSTRAINT uq_saved_pipelines_scope UNIQUE (tenant_id, project_id, id),
        CONSTRAINT fk_saved_pipelines_scope FOREIGN KEY (tenant_id, project_id) REFERENCES projects (tenant_id, id),
        CONSTRAINT ck_saved_pipelines_latest CHECK (latest_revision >= 1)
    )""")
    op.execute(
        "CREATE UNIQUE INDEX uq_saved_pipelines_live_name ON saved_pipelines (tenant_id, project_id, name) WHERE deleted_at IS NULL"
    )
    # spec_json is text, not jsonb: jsonb reorders keys and would break spec_sha256.
    # name and description are per revision so old revisions read back exactly as written.
    op.execute("""CREATE TABLE saved_pipeline_revisions (
        tenant_id uuid NOT NULL, project_id uuid NOT NULL, pipeline_id uuid NOT NULL, revision integer NOT NULL,
        name varchar(100) NOT NULL, description varchar(500) NOT NULL,
        spec_json text NOT NULL, spec_schema_version integer NOT NULL, spec_sha256 char(64) NOT NULL,
        updated_by varchar(128) NOT NULL, created_at timestamptz NOT NULL,
        CONSTRAINT pk_saved_pipeline_revisions PRIMARY KEY (tenant_id, project_id, pipeline_id, revision),
        CONSTRAINT fk_saved_pipeline_revisions_pipeline FOREIGN KEY (tenant_id, project_id, pipeline_id)
            REFERENCES saved_pipelines (tenant_id, project_id, id),
        CONSTRAINT ck_saved_pipeline_revisions_revision CHECK (revision >= 1),
        CONSTRAINT ck_saved_pipeline_revisions_spec_size CHECK (octet_length(spec_json) <= 16384),
        CONSTRAINT ck_saved_pipeline_revisions_spec_version CHECK (spec_schema_version >= 1),
        CONSTRAINT ck_saved_pipeline_revisions_sha CHECK (spec_sha256 ~ '^[0-9a-f]{64}$')
    )""")


def downgrade() -> None:
    op.execute("DROP TABLE saved_pipeline_revisions")
    op.execute("DROP TABLE saved_pipelines")
