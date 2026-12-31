"""Focused live PostgreSQL security & RLS verification tests (no SQLite, no mocks)."""

from __future__ import annotations

import uuid

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from backend.db.models import Document, Organization, User, Workspace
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
def test_postgres_role_separation_and_rls_policies():
    url = _pg_url()
    engine = create_db_engine(url)
    try:
        with engine.connect() as conn:
            # 1. Confirm runtime user is dcr_nexus_app with no superuser/bypassrls
            rol = conn.execute(
                text(
                    "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls "
                    "FROM pg_roles WHERE rolname = 'dcr_nexus_app'"
                )
            ).fetchone()
            assert rol == ("dcr_nexus_app", False, False, False, False)

            # 2. Confirm migration/DDL privileges are separate from runtime
            can_create = conn.execute(
                text("SELECT has_schema_privilege('dcr_nexus_app', 'public', 'CREATE')")
            ).scalar_one()
            assert can_create is False

            # 3. Inspect strict RLS policies on all 4 tenant tables
            policies = conn.execute(
                text(
                    "SELECT tablename, policyname, cmd, qual, with_check "
                    "FROM pg_policies WHERE schemaname = 'public' ORDER BY tablename"
                )
            ).fetchall()
            by_table = {row[0]: row for row in policies}
            assert set(by_table.keys()) == {"datasets", "documents", "ingestion_jobs", "usage_records", "workspaces"}
            for tbl, (_, pname, cmd, qual, with_check) in by_table.items():
                assert pname == f"{tbl}_org_isolation"
                assert cmd == "ALL"
                assert "NULLIF" in (qual or "")
                assert "IS NULL" not in (qual or "")
                assert "NULLIF" in (with_check or "")

            # 4. Confirm dcr_nexus_app cannot bypass RLS even if it attempts SET LOCAL row_security = off
            conn.execute(text("SET LOCAL row_security = off"))
            with pytest.raises(ProgrammingError):
                conn.execute(text("SELECT count(*) FROM documents"))
    finally:
        engine.dispose()


@pytest.mark.external
def test_postgres_rls_crud_missing_context_and_pool_reuse():
    url = _pg_url()
    # Small pool_size=1 to force physical pooled connection reuse across sessions
    engine = create_engine(url, pool_size=1, max_overflow=0, pool_pre_ping=True)
    factory = create_session_factory(engine)

    user_id = uuid.uuid4()
    org_a_id = uuid.uuid4()
    org_b_id = uuid.uuid4()
    ws_a_id = uuid.uuid4()
    ws_b_id = uuid.uuid4()
    doc_a_id = uuid.uuid4()
    doc_b_id = uuid.uuid4()

    try:
        # Setup test user and two isolated organizations
        with factory() as db:
            db.add(User(id=user_id, email=f"sec-{user_id.hex[:8]}@test.local", full_name="Sec Test"))
            db.flush()
            db.add(Organization(id=org_a_id, name="Sec Org A", slug=f"sec-a-{org_a_id.hex[:8]}", created_by=user_id))
            db.add(Organization(id=org_b_id, name="Sec Org B", slug=f"sec-b-{org_b_id.hex[:8]}", created_by=user_id))
            db.commit()

        # Insert Workspace A + Doc A under Org A context
        with factory() as db:
            set_rls_tenant_context(db, org_a_id)
            db.add(Workspace(id=ws_a_id, organization_id=org_a_id, name="WS A", slug="ws-a", created_by=user_id))
            db.flush()
            db.add(Document(id=doc_a_id, organization_id=org_a_id, workspace_id=ws_a_id, uploaded_by=user_id, dcr_doc_id="dcr-a", title="Secret A"))
            db.commit()

        # Insert Workspace B + Doc B under Org B context (reusing the SAME pooled connection!)
        with factory() as db:
            set_rls_tenant_context(db, org_b_id)
            db.add(Workspace(id=ws_b_id, organization_id=org_b_id, name="WS B", slug="ws-b", created_by=user_id))
            db.flush()
            db.add(Document(id=doc_b_id, organization_id=org_b_id, workspace_id=ws_b_id, uploaded_by=user_id, dcr_doc_id="dcr-b", title="Secret B"))
            db.commit()

        # 1. Missing tenant context on reused pooled connection -> MUST NOT see or insert rows
        with factory() as db:
            setting = db.execute(text("SELECT current_setting('app.current_org_id', true)")).scalar_one()
            assert not setting  # cleared by transaction end!
            assert db.execute(select(Document).where(Document.id.in_([doc_a_id, doc_b_id]))).scalars().all() == []
            assert db.execute(select(Workspace).where(Workspace.id.in_([ws_a_id, ws_b_id]))).scalars().all() == []

            # INSERT without tenant context -> blocked by WITH CHECK
            with pytest.raises(ProgrammingError):
                db.add(Document(id=uuid.uuid4(), organization_id=org_a_id, workspace_id=ws_a_id, uploaded_by=user_id, dcr_doc_id="x", title="No Ctx"))
                db.flush()
            db.rollback()

        # 2. Org A context -> sees ONLY Doc A; cannot SELECT, UPDATE, DELETE, or INSERT into Org B
        with factory() as db:
            set_rls_tenant_context(db, org_a_id)
            docs = db.execute(select(Document).where(Document.id.in_([doc_a_id, doc_b_id]))).scalars().all()
            assert [d.id for d in docs] == [doc_a_id]

            # UPDATE targeting Org B row affects 0 rows
            upd = db.execute(text("UPDATE documents SET title = 'Hacked' WHERE id = :id"), {"id": doc_b_id})
            assert upd.rowcount == 0

            # DELETE targeting Org B row affects 0 rows
            dele = db.execute(text("DELETE FROM documents WHERE id = :id"), {"id": doc_b_id})
            assert dele.rowcount == 0

            # INSERT with Org B organization_id under Org A context -> blocked by WITH CHECK
            with pytest.raises(ProgrammingError):
                db.add(Document(id=uuid.uuid4(), organization_id=org_b_id, workspace_id=ws_b_id, uploaded_by=user_id, dcr_doc_id="x2", title="Cross Insert"))
                db.flush()
            db.rollback()

        # 3. Org B context -> sees ONLY Doc B (and title was NOT hacked)
        with factory() as db:
            set_rls_tenant_context(db, org_b_id)
            doc_b = db.execute(select(Document).where(Document.id == doc_b_id)).scalar_one()
            assert doc_b.title == "Secret B"
            assert db.execute(select(Document).where(Document.id == doc_a_id)).scalar_one_or_none() is None
            db.rollback()

    finally:
        # Clean up test rows in reverse FK order
        with factory() as db:
            set_rls_tenant_context(db, org_a_id)
            db.execute(text("DELETE FROM documents WHERE id = :id"), {"id": doc_a_id})
            db.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws_a_id})
            db.commit()
        with factory() as db:
            set_rls_tenant_context(db, org_b_id)
            db.execute(text("DELETE FROM documents WHERE id = :id"), {"id": doc_b_id})
            db.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws_b_id})
            db.commit()
        with factory() as db:
            db.execute(text("DELETE FROM organizations WHERE id IN (:a, :b)"), {"a": org_a_id, "b": org_b_id})
            db.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})
            db.commit()
        engine.dispose()


@pytest.mark.external
def test_fastapi_runtime_uses_dcr_nexus_app():
    _pg_url()
    app = create_app()

    @app.get("/_test/runtime-user")
    def _runtime_user(db: Session = Depends(get_db)):
        user = db.execute(text("SELECT current_user")).scalar_one()
        return {"current_user": user}

    with TestClient(app) as client:
        res = client.get("/_test/runtime-user")
        assert res.status_code == 200
        assert res.json()["current_user"] == "dcr_nexus_app"
