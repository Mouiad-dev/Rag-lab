"""Encrypted provider credentials and durable audit records (ADR-0034)."""

from alembic import op

revision = "0027_credentials"
down_revision = "0026_controls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE provider_credentials (
        id uuid NOT NULL,
        tenant_id uuid NOT NULL,
        endpoint_id varchar(128) NOT NULL,
        name varchar(80) NOT NULL,
        key_id varchar(64) NOT NULL,
        nonce bytea NOT NULL,
        ciphertext bytea NOT NULL,
        last4 varchar(4),
        created_by varchar(128) NOT NULL,
        created_at timestamptz NOT NULL,
        updated_by varchar(128) NOT NULL,
        updated_at timestamptz NOT NULL,
        last_test_status varchar(16),
        last_tested_at timestamptz,
        CONSTRAINT pk_provider_credentials PRIMARY KEY (id),
        CONSTRAINT uq_provider_credentials_tenant_endpoint UNIQUE (tenant_id, endpoint_id),
        CONSTRAINT ck_provider_credentials_name_length CHECK (length(name) BETWEEN 1 AND 80),
        CONSTRAINT ck_provider_credentials_key_id CHECK (key_id ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'),
        CONSTRAINT ck_provider_credentials_nonce_length CHECK (octet_length(nonce) = 12),
        CONSTRAINT ck_provider_credentials_ciphertext_length CHECK (octet_length(ciphertext) >= 17),
        CONSTRAINT ck_provider_credentials_last4_length CHECK (last4 IS NULL OR length(last4) = 4),
        CONSTRAINT ck_provider_credentials_last_test_status CHECK
            (last_test_status IS NULL OR last_test_status IN ('ok','auth_failed','unreachable','failed','not_tested'))
    )""")
    op.execute("""CREATE TABLE credential_audit (
        id uuid NOT NULL,
        tenant_id uuid NOT NULL,
        action varchar(16) NOT NULL,
        actor varchar(128) NOT NULL,
        at timestamptz NOT NULL,
        credential_id uuid NOT NULL,
        endpoint_id varchar(128) NOT NULL,
        CONSTRAINT pk_credential_audit PRIMARY KEY (id),
        CONSTRAINT ck_credential_audit_action CHECK
            (action IN ('created','renamed','key_replaced','deleted','tested','rotated'))
    )""")
    op.execute("CREATE INDEX ix_credential_audit_tenant_at ON credential_audit (tenant_id, at)")


def downgrade() -> None:
    op.execute("DROP TABLE credential_audit")
    op.execute("DROP TABLE provider_credentials")
