"""Stage 3: file storage columns on documents/datasets and ingestion_jobs table with strict RLS.

Revision ID: 0003_stage3_ingestion_and_storage
Revises: 0002_strict_rls_policies
Create Date: 2026-12-12
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

from backend.db.base import JSONType

revision = "0003_stage3_ingestion_storage"
down_revision = "0002_strict_rls_policies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("storage_bucket", sa.String(length=255), nullable=True))
    op.add_column("documents", sa.Column("storage_key", sa.String(length=1024), nullable=True))
    op.add_column("documents", sa.Column("extracted_text_key", sa.String(length=1024), nullable=True))
    op.add_column("documents", sa.Column("original_filename", sa.String(length=500), nullable=True))
    op.add_column("documents", sa.Column("mime_type", sa.String(length=255), nullable=True))
    op.add_column("documents", sa.Column("file_size_bytes", sa.BigInteger(), nullable=True))
    op.add_column("documents", sa.Column("page_count", sa.Integer(), nullable=True))
    op.add_column("documents", sa.Column("chunk_count", sa.Integer(), nullable=True))
    op.add_column(
        "documents",
        sa.Column("processing_status", sa.String(length=32), nullable=False, server_default="completed"),
    )

    op.add_column("datasets", sa.Column("storage_bucket", sa.String(length=255), nullable=True))
    op.add_column("datasets", sa.Column("storage_key", sa.String(length=1024), nullable=True))
    op.add_column("datasets", sa.Column("normalized_storage_key", sa.String(length=1024), nullable=True))
    op.add_column("datasets", sa.Column("original_filename", sa.String(length=500), nullable=True))
    op.add_column("datasets", sa.Column("mime_type", sa.String(length=255), nullable=True))
    op.add_column("datasets", sa.Column("file_size_bytes", sa.BigInteger(), nullable=True))
    op.add_column("datasets", sa.Column("column_count", sa.Integer(), nullable=True))
    op.add_column("datasets", sa.Column("preview_json", JSONType, nullable=False, server_default="{}"))
    op.add_column("datasets", sa.Column("cleaning_summary_json", JSONType, nullable=False, server_default="{}"))
    op.add_column(
        "datasets",
        sa.Column("processing_status", sa.String(length=32), nullable=False, server_default="completed"),
    )

    op.create_table(
        "ingestion_jobs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("organization_id", sa.Uuid(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("progress_pct", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ingestion_jobs_org_ws_created", "ingestion_jobs", ["organization_id", "workspace_id", "created_at"])
    op.create_index("ix_ingestion_jobs_resource", "ingestion_jobs", ["resource_type", "resource_id"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE ingestion_jobs ENABLE ROW LEVEL SECURITY;")
        op.execute(
            "CREATE POLICY ingestion_jobs_org_isolation ON ingestion_jobs "
            "USING (organization_id::text = NULLIF(current_setting('app.current_org_id', true), '')) "
            "WITH CHECK (organization_id::text = NULLIF(current_setting('app.current_org_id', true), ''));"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS ingestion_jobs_org_isolation ON ingestion_jobs;")
        op.execute("ALTER TABLE ingestion_jobs DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_ingestion_jobs_resource", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_org_ws_created", table_name="ingestion_jobs")
    op.drop_table("ingestion_jobs")

    for col in (
        "processing_status",
        "cleaning_summary_json",
        "preview_json",
        "column_count",
        "file_size_bytes",
        "mime_type",
        "original_filename",
        "normalized_storage_key",
        "storage_key",
        "storage_bucket",
    ):
        op.drop_column("datasets", col)

    for col in (
        "processing_status",
        "chunk_count",
        "page_count",
        "file_size_bytes",
        "mime_type",
        "original_filename",
        "extracted_text_key",
        "storage_key",
        "storage_bucket",
    ):
        op.drop_column("documents", col)
