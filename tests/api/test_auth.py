"""Authentication and session lifecycle tests."""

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
def auth_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "auth_test.sqlite3"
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


@pytest.mark.integration
def test_register_login_me_refresh_and_logout_flow(auth_client: TestClient):
    # 1. Register
    reg = auth_client.post(
        "/api/v1/auth/register",
        json={"email": "alice@org-a.com", "password": "StrongPassword123!", "full_name": "Alice"},
    )
    assert reg.status_code == 201
    reg_body = reg.json()
    assert reg_body["user"]["email"] == "alice@org-a.com"
    assert reg_body["user"]["is_platform_admin"] is False
    access_1 = reg_body["access_token"]
    refresh_1 = reg_body["refresh_token"]

    # 2. Duplicate registration -> 409
    dup = auth_client.post(
        "/api/v1/auth/register",
        json={"email": "alice@org-a.com", "password": "StrongPassword123!", "full_name": "Alice"},
    )
    assert dup.status_code == 409

    # 3. /me without token -> 401
    me_unauth = auth_client.get("/api/v1/auth/me")
    assert me_unauth.status_code == 401

    # 4. /me with token -> 200
    me_ok = auth_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_1}"})
    assert me_ok.status_code == 200
    assert me_ok.json()["email"] == "alice@org-a.com"

    # 5. Wrong password -> 401
    bad_login = auth_client.post(
        "/api/v1/auth/login",
        json={"email": "alice@org-a.com", "password": "WrongPassword!"},
    )
    assert bad_login.status_code == 401

    # 6. Refresh token rotation
    ref_ok = auth_client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert ref_ok.status_code == 200
    access_2 = ref_ok.json()["access_token"]
    refresh_2 = ref_ok.json()["refresh_token"]
    assert refresh_2 != refresh_1

    # Reusing rotated refresh_1 must fail -> 401
    ref_replay = auth_client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert ref_replay.status_code == 401

    # 7. Logout revokes refresh_2
    logout_res = auth_client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_2},
        headers={"Authorization": f"Bearer {access_2}"},
    )
    assert logout_res.status_code == 204

    ref_after_logout = auth_client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_2})
    assert ref_after_logout.status_code == 401
