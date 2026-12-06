# ruff: noqa: E501
"""API tokens (digest only), auth audit and project auth policies (ADR-0030)."""

from alembic import op

revision = "0021_auth"
down_revision = "0020_experiment_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Only the SHA-256 digest of a token is stored, never the token. project_ids is an array, so it has no
    # foreign key; tenant and project scope is checked by the repositories on every scoped query.
    op.execute("""CREATE TABLE api_tokens (
        id uuid PRIMARY KEY, public_id char(8) NOT NULL, sha256 char(64) NOT NULL,
        tenant_id uuid NOT NULL, project_ids uuid[] NOT NULL,
        actor_id varchar(128) NOT NULL, role varchar(16) NOT NULL, created_by varchar(128) NOT NULL,
        created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
        revoked_at timestamptz, revoked_by varchar(128),
        CONSTRAINT uq_api_tokens_sha256 UNIQUE (sha256),
        CONSTRAINT uq_api_tokens_public_id UNIQUE (public_id),
        CONSTRAINT ck_api_tokens_sha CHECK (sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_api_tokens_public_id CHECK (public_id ~ '^[a-z2-7]{8}$'),
        CONSTRAINT ck_api_tokens_projects CHECK (cardinality(project_ids) >= 1),
        CONSTRAINT ck_api_tokens_role CHECK (role IN ('member','admin')),
        CONSTRAINT ck_api_tokens_actor CHECK (actor_id ~ '^[a-z0-9][a-z0-9._-]{0,127}$' AND actor_id <> 'local-dev'),
        CONSTRAINT ck_api_tokens_created_by CHECK (created_by ~ '^[a-z0-9][a-z0-9._-]{0,127}$'),
        CONSTRAINT ck_api_tokens_expiry CHECK (expires_at > created_at),
        CONSTRAINT ck_api_tokens_revoked CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
    )""")
    op.execute("CREATE INDEX ix_api_tokens_tenant_created ON api_tokens (tenant_id, created_at DESC)")
    op.execute("""CREATE TABLE auth_audit (
        id uuid PRIMARY KEY, tenant_id uuid NOT NULL, action varchar(32) NOT NULL, actor varchar(128) NOT NULL,
        at timestamptz NOT NULL, token_id uuid, project_id uuid, allow_self_approval boolean,
        CONSTRAINT ck_auth_audit_action CHECK (action IN ('token_created','token_revoked','bootstrap','self_approval_policy_set')),
        CONSTRAINT ck_auth_audit_actor CHECK (actor ~ '^[a-z0-9][a-z0-9._-]{0,127}$'),
        CONSTRAINT ck_auth_audit_token CHECK (action NOT IN ('token_created','token_revoked') OR token_id IS NOT NULL),
        CONSTRAINT ck_auth_audit_policy CHECK ((action = 'self_approval_policy_set') = (allow_self_approval IS NOT NULL)),
        CONSTRAINT ck_auth_audit_policy_project CHECK (action <> 'self_approval_policy_set' OR project_id IS NOT NULL)
    )""")
    op.execute("CREATE INDEX ix_auth_audit_tenant_at ON auth_audit (tenant_id, at DESC)")
    op.execute("""CREATE TABLE project_auth_policies (
        tenant_id uuid NOT NULL, project_id uuid NOT NULL, allow_self_approval boolean NOT NULL,
        updated_by varchar(128) NOT NULL, updated_at timestamptz NOT NULL,
        CONSTRAINT pk_project_auth_policies PRIMARY KEY (tenant_id, project_id),
        CONSTRAINT ck_project_auth_policies_actor CHECK (updated_by ~ '^[a-z0-9][a-z0-9._-]{0,127}$')
    )""")


def downgrade() -> None:
    op.execute("DROP TABLE project_auth_policies")
    op.execute("DROP TABLE auth_audit")
    op.execute("DROP TABLE api_tokens")
