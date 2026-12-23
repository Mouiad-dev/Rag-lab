# ruff: noqa: E501
"""Tenant users and refresh-token sessions (ADR-0033).

Downgrade deletes auth_audit rows for user actions because those actions are not valid in the
restored pre-user schema. This is an intentional lossy downgrade.
"""

from alembic import op

revision = "0024_users_and_sessions"
down_revision = "0023_pdf_page_sets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE users (
        id uuid PRIMARY KEY, tenant_id uuid NOT NULL, username varchar(64) NOT NULL,
        display_name varchar(80) NOT NULL, password_hash text NOT NULL, role varchar(16) NOT NULL,
        project_ids uuid[] NOT NULL, disabled boolean NOT NULL DEFAULT false,
        must_change_password boolean NOT NULL DEFAULT false, created_by varchar(128) NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(), password_changed_at timestamptz NOT NULL,
        last_login_at timestamptz,
        CONSTRAINT uq_users_username UNIQUE (username),
        CONSTRAINT uq_users_tenant_id UNIQUE (tenant_id, id),
        CONSTRAINT ck_users_username CHECK (username ~ '^[a-z0-9][a-z0-9._-]{2,63}$' AND username <> 'local-dev'),
        CONSTRAINT ck_users_role CHECK (role IN ('member','admin')),
        CONSTRAINT ck_users_projects CHECK (cardinality(project_ids) >= 1),
        CONSTRAINT ck_users_password_hash CHECK (password_hash LIKE '$argon2id$%'),
        CONSTRAINT ck_users_created_by CHECK (created_by ~ '^[a-z0-9][a-z0-9._-]{0,127}$')
    )""")
    op.execute("CREATE INDEX ix_users_tenant_created ON users (tenant_id, created_at DESC)")
    op.execute("""CREATE TABLE refresh_tokens (
        id uuid PRIMARY KEY, family_id uuid NOT NULL, tenant_id uuid NOT NULL,
        user_id uuid NOT NULL, sha256 char(64) NOT NULL UNIQUE,
        persistent boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        expires_at timestamptz NOT NULL, used_at timestamptz, revoked_at timestamptz,
        CONSTRAINT ck_refresh_tokens_sha CHECK (sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_refresh_tokens_expiry CHECK (expires_at > created_at),
        -- tenant-safe link: a refresh row can never point at a user in another tenant
        CONSTRAINT fk_refresh_tokens_user FOREIGN KEY (tenant_id, user_id)
            REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )""")
    op.execute("CREATE INDEX ix_refresh_tokens_tenant_family ON refresh_tokens (tenant_id, family_id)")
    op.execute("CREATE INDEX ix_refresh_tokens_tenant_user ON refresh_tokens (tenant_id, user_id)")
    op.execute("ALTER TABLE auth_audit ADD COLUMN user_id uuid")
    op.execute("ALTER TABLE auth_audit DROP CONSTRAINT ck_auth_audit_action")
    op.execute("""ALTER TABLE auth_audit ADD CONSTRAINT ck_auth_audit_action CHECK (action IN (
        'token_created','token_revoked','bootstrap','self_approval_policy_set','user_created','user_updated',
        'user_disabled','user_enabled','password_reset','password_changed'))""")
    op.execute("""ALTER TABLE auth_audit ADD CONSTRAINT ck_auth_audit_user CHECK (
        action NOT IN ('user_created','user_updated','user_disabled','user_enabled','password_reset','password_changed')
        OR user_id IS NOT NULL)""")
    op.execute("CREATE INDEX ix_api_tokens_tenant_actor ON api_tokens (tenant_id, actor_id)")


def downgrade() -> None:
    op.execute("DROP INDEX ix_api_tokens_tenant_actor")
    op.execute("ALTER TABLE auth_audit DROP CONSTRAINT ck_auth_audit_user")
    op.execute("ALTER TABLE auth_audit DROP CONSTRAINT ck_auth_audit_action")
    op.execute("""DELETE FROM auth_audit WHERE action IN (
        'user_created','user_updated','user_disabled','user_enabled','password_reset','password_changed')""")
    op.execute("""ALTER TABLE auth_audit ADD CONSTRAINT ck_auth_audit_action CHECK (
        action IN ('token_created','token_revoked','bootstrap','self_approval_policy_set'))""")
    op.execute("ALTER TABLE auth_audit DROP COLUMN user_id")
    op.execute("DROP TABLE refresh_tokens")
    op.execute("DROP TABLE users")
