"""Live PostgreSQL integration tests (no SQLite, no mocks)."""

from __future__ import annotations

import uuid

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.db.models import AuditLog, Role
from backend.db.session import (
    create_db_engine,
    create_session_factory,
    get_database_url,
    get_db,
    set_rls_tenant_context,
)
from backend.main import create_app


def _pg_url() -> str:
    url = get_database_url()
    if not url.startswith("postgresql"):
        pytest.skip("Live PostgreSQL DATABASE_URL not configured in .env")
    return url


@pytest.mark.external
def test_postgres_connection_schema_and_rls():
    url = _pg_url()
    engine = create_db_engine(url)
    try:
        with engine.connect() as conn:
            db_name, user_name = conn.execute(
                text("SELECT current_database(), current_user")
            ).fetchone()
            assert db_name == "dcr_nexus"
            assert user_name == "dcr_nexus_app"

            rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert rev == "0002_strict_rls_policies"

            rls_rows = conn.execute(
                text(
                    "SELECT relname, relrowsecurity FROM pg_class "
                    "WHERE relname IN ('workspaces', 'documents', 'datasets', 'usage_records')"
                )
            ).fetchall()
            assert len(rls_rows) == 4
            assert all(row[1] is True for row in rls_rows)

        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        expected = {
            "alembic_version",
            "users",
            "user_credentials",
            "user_sessions",
            "roles",
            "permissions",
            "role_permissions",
            "organizations",
            "organization_members",
            "organization_invitations",
            "workspaces",
            "workspace_members",
            "documents",
            "datasets",
            "audit_logs",
            "usage_records",
        }
        assert expected.issubset(tables)
        assert len(inspector.get_foreign_keys("workspaces")) >= 2
        assert len(inspector.get_indexes("documents")) >= 2
    finally:
        engine.dispose()


@pytest.mark.external
def test_postgres_session_commit_rollback_and_rls_context():
    url = _pg_url()
    engine = create_db_engine(url)
    factory = create_session_factory(engine)
    marker_id = str(uuid.uuid4())
    try:
        # 1. Rollback test
        with factory() as db:
            db.add(
                AuditLog(
                    action="pg.rollback.test",
                    resource_type="test",
                    resource_id=marker_id,
                    outcome="success",
                )
            )
            db.flush()
            db.rollback()

        with factory() as db:
            found = db.execute(
                select(AuditLog).where(AuditLog.resource_id == marker_id)
            ).scalar_one_or_none()
            assert found is None

        # 2. Commit + cleanup + RLS context test
        with factory() as db:
            set_rls_tenant_context(db, uuid.uuid4())
            val = db.execute(text("SELECT current_setting('app.current_org_id', true)")).scalar_one()
            assert val != ""
            row = AuditLog(
                action="pg.commit.test",
                resource_type="test",
                resource_id=marker_id,
                outcome="success",
            )
            db.add(row)
            db.commit()

        with factory() as db:
            row = db.execute(
                select(AuditLog).where(AuditLog.resource_id == marker_id)
            ).scalar_one()
            assert row.action == "pg.commit.test"
            db.delete(row)
            db.commit()
    finally:
        engine.dispose()


@pytest.mark.external
def test_fastapi_get_db_integration_and_safe_failure():
    _pg_url()
    app = create_app()

    @app.get("/_test/db-roles-count")
    def _roles_count(db: Session = Depends(get_db)):
        roles = db.execute(select(Role)).scalars().all()
        return {"count": len(roles)}

    with TestClient(app) as client:
        res = client.get("/_test/db-roles-count")
        assert res.status_code == 200
        assert res.json()["count"] == 6

    # Bad password must raise OperationalError cleanly
    bad_engine = create_db_engine(
        "postgresql+psycopg://dcr_nexus_app:wrong_password_123@localhost:5432/dcr_nexus"
    )
    try:
        with pytest.raises(OperationalError):
            with bad_engine.connect():
                pass
    finally:
        bad_engine.dispose()
