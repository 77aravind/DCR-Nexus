"""Tenant-aware Document and Dataset metadata tests."""

from __future__ import annotations

from pathlib import Path
from typing import Generator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.db.seed import seed_rbac
from backend.db.session import create_db_engine, create_session_factory, get_db
from backend.main import create_app


@pytest.fixture()
def resource_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "resources_test.sqlite3"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-unit-tests-only")

    command.upgrade(Config("alembic.ini"), "head")
    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    with factory() as db:
        seed_rbac(db)
        db.commit()

    def override_get_db() -> Generator[Session, None, None]:
        db = factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client
    engine.dispose()


def _setup_org_ws(client: TestClient, email: str, org_slug: str) -> tuple[dict, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": email.split("@")[0]},
    ).json()
    headers = {"Authorization": f"Bearer {reg['access_token']}"}
    org = client.post(
        "/api/v1/organizations",
        json={"name": org_slug, "slug": org_slug},
        headers=headers,
    ).json()
    ws = client.post(
        f"/api/v1/organizations/{org['id']}/workspaces",
        json={"name": "Default", "slug": "default"},
        headers=headers,
    ).json()
    return headers, ws["id"]


@pytest.mark.integration
def test_document_and_dataset_tenant_isolation(resource_client: TestClient):
    h_a, ws_a = _setup_org_ws(resource_client, "a@orga.com", "org-a")
    h_b, ws_b = _setup_org_ws(resource_client, "b@orgb.com", "org-b")

    # Register document & dataset in Org A
    doc_a = resource_client.post(
        f"/api/v1/workspaces/{ws_a}/documents",
        json={"title": "Org A Confidential", "source_type": "pdf"},
        headers=h_a,
    )
    assert doc_a.status_code == 201
    doc_a_id = doc_a.json()["id"]

    ds_a = resource_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets",
        json={"name": "Org A Sales", "source_type": "csv", "row_count": 500},
        headers=h_a,
    )
    assert ds_a.status_code == 201
    ds_a_id = ds_a.json()["id"]

    # Org B cannot access Org A's document or dataset
    assert resource_client.get(f"/api/v1/workspaces/{ws_a}/documents/{doc_a_id}", headers=h_b).status_code == 403
    assert resource_client.get(f"/api/v1/workspaces/{ws_a}/datasets/{ds_a_id}", headers=h_b).status_code == 403
    # Even using Org B's workspace_id with Org A's document_id returns 404
    assert resource_client.get(f"/api/v1/workspaces/{ws_b}/documents/{doc_a_id}", headers=h_b).status_code == 404
    assert resource_client.get(f"/api/v1/workspaces/{ws_b}/datasets/{ds_a_id}", headers=h_b).status_code == 404

    # Org A can update and soft-delete
    upd = resource_client.patch(
        f"/api/v1/workspaces/{ws_a}/documents/{doc_a_id}",
        json={"title": "Org A Updated"},
        headers=h_a,
    )
    assert upd.status_code == 200
    assert upd.json()["title"] == "Org A Updated"

    dele = resource_client.delete(f"/api/v1/workspaces/{ws_a}/documents/{doc_a_id}", headers=h_a)
    assert dele.status_code == 204
    assert resource_client.get(f"/api/v1/workspaces/{ws_a}/documents/{doc_a_id}", headers=h_a).status_code == 404
