"""Enforce strict fail-closed RLS policies and add resolve_workspace_org_id helper.

Revision ID: 0002_strict_rls_policies
Revises: 0001_initial_saas_schema
Create Date: 2026-12-10
"""
from __future__ import annotations

from alembic import op

revision = "0002_strict_rls_policies"
down_revision = "0001_initial_saas_schema"
branch_labels = None
depends_on = None

RLS_TABLES = ("workspaces", "documents", "datasets", "usage_records")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_org_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(
            f"CREATE POLICY {table}_org_isolation ON {table} "
            f"USING (organization_id::text = NULLIF(current_setting('app.current_org_id', true), '')) "
            f"WITH CHECK (organization_id::text = NULLIF(current_setting('app.current_org_id', true), ''));"
        )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_workspace_org_id(ws_id uuid)
        RETURNS uuid
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = public
        AS $$
            SELECT organization_id FROM workspaces WHERE id = ws_id;
        $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dcr_nexus_app') THEN
                GRANT EXECUTE ON FUNCTION resolve_workspace_org_id(uuid) TO dcr_nexus_app;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute("DROP FUNCTION IF EXISTS resolve_workspace_org_id(uuid);")
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_org_isolation ON {table};")
        op.execute(
            f"CREATE POLICY {table}_org_isolation ON {table} "
            f"USING (current_setting('app.current_org_id', true) IS NULL "
            f"OR current_setting('app.current_org_id', true) = '' "
            f"OR organization_id::text = current_setting('app.current_org_id', true));"
        )
