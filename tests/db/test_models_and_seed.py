"""Database schema, Alembic migration, and RBAC seed tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select

from backend.db.models import Permission, Role
from backend.db.seed import ROLE_DEFINITIONS, seed_rbac
from backend.db.session import create_db_engine, create_session_factory


@pytest.mark.unit
def test_alembic_upgrade_and_rbac_seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "test_saas.sqlite3"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)

    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    expected_tables = {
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
    assert expected_tables.issubset(tables)

    factory = create_session_factory(engine)
    with factory() as db:
        seed_rbac(db)
        # Verify idempotency by running twice
        seed_rbac(db)
        db.commit()

        roles = db.execute(select(Role)).scalars().all()
        perms = db.execute(select(Permission)).scalars().all()
        assert {r.name for r in roles} == set(ROLE_DEFINITIONS.keys())
        assert len(perms) >= 15

    engine.dispose()
