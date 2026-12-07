# ruff: noqa: E501
"""Scoped immutable PDF page sets (ADR-0031 D4).

The composite FK has no ON DELETE clause, like index_version_views: deleting an extraction view that has a
page set is rejected (deletion gap recorded in ADR-0031). Raw SQL; not mirrored in models.py.
"""

from alembic import op

revision = "0023_pdf_page_sets"
down_revision = "0022_job_schedule_unique"
branch_labels = None
depends_on = None

_STATEMENTS = (
    """CREATE TABLE pdf_page_sets (
        id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL, extraction_view_id uuid NOT NULL,
        geometry_scheme varchar(64) NOT NULL, pdfium_version varchar(64) NOT NULL, page_count integer NOT NULL,
        manifest_key varchar(512) NOT NULL, manifest_sha256 varchar(64) NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        CONSTRAINT fk_pdf_page_sets_view FOREIGN KEY (tenant_id, project_id, extraction_view_id) REFERENCES extraction_views (tenant_id, project_id, id),
        CONSTRAINT uq_pdf_page_sets_view_scheme UNIQUE (tenant_id, project_id, extraction_view_id, geometry_scheme),
        CONSTRAINT ck_pdf_page_sets_page_count CHECK (page_count >= 1),
        CONSTRAINT ck_pdf_page_sets_manifest_sha256 CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$')
    )""",
    """CREATE FUNCTION pdf_page_sets_reject_update() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'pdf_page_sets rows are immutable' USING ERRCODE = 'integrity_constraint_violation';
    END $$""",
    """CREATE TRIGGER pdf_page_sets_no_update BEFORE UPDATE ON pdf_page_sets
        FOR EACH ROW EXECUTE FUNCTION pdf_page_sets_reject_update()""",
)


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE pdf_page_sets")
    op.execute("DROP FUNCTION pdf_page_sets_reject_update()")
