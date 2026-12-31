"""Organization, workspace, RBAC, and cross-tenant isolation tests."""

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
def saas_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "orgs_ws_test.sqlite3"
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


def _register(client: TestClient, email: str, name: str) -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": name},
    )
    assert res.status_code == 201
    return res.json()


@pytest.mark.integration
def test_org_workspace_rbac_and_isolation(saas_client: TestClient):
    alice = _register(saas_client, "alice@orga.com", "Alice")
    bob = _register(saas_client, "bob@orgb.com", "Bob")
    carol = _register(saas_client, "carol@orga.com", "Carol")

    alice_h = {"Authorization": f"Bearer {alice['access_token']}"}
    bob_h = {"Authorization": f"Bearer {bob['access_token']}"}
    carol_h = {"Authorization": f"Bearer {carol['access_token']}"}

    # 1. Alice creates Org A; Bob creates Org B
    org_a = saas_client.post(
        "/api/v1/organizations",
        json={"name": "Org A", "slug": "org-a"},
        headers=alice_h,
    ).json()
    org_b = saas_client.post(
        "/api/v1/organizations",
        json={"name": "Org B", "slug": "org-b"},
        headers=bob_h,
    ).json()

    # 2. Cross-org access denied
    assert saas_client.get(f"/api/v1/organizations/{org_b['id']}", headers=alice_h).status_code == 403
    assert saas_client.get(f"/api/v1/organizations/{org_a['id']}", headers=bob_h).status_code == 403

    # 3. Alice creates Workspace A1; Bob cannot access it
    ws_a1 = saas_client.post(
        f"/api/v1/organizations/{org_a['id']}/workspaces",
        json={"name": "Finance", "slug": "finance"},
        headers=alice_h,
    ).json()
    assert saas_client.get(f"/api/v1/workspaces/{ws_a1['id']}", headers=bob_h).status_code == 403

    # 4. Alice invites Carol as viewer -> Carol accepts
    inv = saas_client.post(
        f"/api/v1/organizations/{org_a['id']}/invitations",
        json={"email": "carol@orga.com", "role": "viewer"},
        headers=alice_h,
    )
    assert inv.status_code == 201
    invite_token = inv.json()["invite_token"]

    acc = saas_client.post(
        "/api/v1/invitations/accept",
        json={"invite_token": invite_token},
        headers=carol_h,
    )
    assert acc.status_code == 200
    assert acc.json()["role"] == "viewer"

    # 5. Carol cannot elevate her own role -> 403
    self_elev = saas_client.patch(
        f"/api/v1/organizations/{org_a['id']}/members/{carol['user']['id']}",
        json={"role": "org_owner"},
        headers=carol_h,
    )
    assert self_elev.status_code == 403

    # 6. Alice adds Carol to Workspace A1 as workspace_admin; Carol still cannot update Org A
    ws_add = saas_client.post(
        f"/api/v1/workspaces/{ws_a1['id']}/members",
        json={"user_id": carol["user"]["id"], "role": "workspace_admin"},
        headers=alice_h,
    )
    assert ws_add.status_code == 201

    assert saas_client.get(f"/api/v1/workspaces/{ws_a1['id']}", headers=carol_h).status_code == 200
    assert (
        saas_client.patch(
            f"/api/v1/organizations/{org_a['id']}",
            json={"name": "Hacked Org A"},
            headers=carol_h,
        ).status_code
        == 403
    )
