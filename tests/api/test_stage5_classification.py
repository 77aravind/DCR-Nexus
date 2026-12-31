"""Stage 5 Classification tests: classification_base_v1, normalization, retraining, and isolation."""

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
from backend.workers.celery_app import celery_app


@pytest.fixture()
def clf_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "stage5_clf.sqlite3"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-unit-tests-only")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "obj_store"))
    monkeypatch.setenv("ML_WORKSPACE_MODELS_DIR", str(tmp_path / "ws_models"))
    monkeypatch.setenv("MLFLOW_TRACKING_URI", (tmp_path / "mlruns").as_uri())
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    celery_app.conf.task_always_eager = True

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


def _setup_tenant(client: TestClient, email: str, slug: str) -> tuple[dict, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": slug},
    ).json()
    h = {"Authorization": f"Bearer {reg['access_token']}"}
    org = client.post("/api/v1/organizations", json={"name": slug, "slug": slug}, headers=h).json()
    ws = client.post(
        f"/api/v1/organizations/{org['id']}/workspaces",
        json={"name": "Classification", "slug": "clf"},
        headers=h,
    ).json()
    return h, ws["id"]


@pytest.mark.integration
def test_classification_base_routing_retraining_usage_and_isolation(clf_client: TestClient):
    h_a, ws_a = _setup_tenant(clf_client, "a@clf.com", "org-a-clf")
    h_b, ws_b = _setup_tenant(clf_client, "b@clf.com", "org-b-clf")

    # 1. Cold start -> base model dcr_nexus_classification_base
    st0 = clf_client.get(f"/api/v1/workspaces/{ws_a}/ml/classification/model-status", headers=h_a)
    assert st0.status_code == 200
    assert st0.json()["active_model_source"] == "base"
    assert st0.json()["base_model_name"] == "dcr_nexus_classification_base"
    assert st0.json()["has_workspace_model"] is False

    # 2. Upload 40-row labeled customer dataset with company aliases (customer_id, tenure_months, monthly_amount, plan, churn)
    rows = ["customer_id,tenure_months,monthly_amount,plan,churn"]
    for i in range(40):
        tenure = 2 + (i % 24)
        amt = 120.0 - tenure * 2.5
        plan = "Month-to-month" if tenure < 10 else "Two year"
        churn = 1 if tenure < 10 else 0
        rows.append(f"CUST-{i:03d},{tenure},{amt:.2f},{plan},{churn}")
    csv_bytes = "\n".join(rows).encode("utf-8")

    up = clf_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/datasets",
        files={"file": ("customers.csv", csv_bytes, "text/csv")},
        data={"name": "Customers"},
        headers=h_a,
    )
    assert up.status_code == 202
    ds_id = up.json()["dataset_id"]

    # 3. Classify using base model (alias normalization: tenure_months -> tenure, monthly_amount -> MonthlyCharges, plan -> Contract)
    c1 = clf_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/classify",
        json={"top_k": 5},
        headers=h_a,
    )
    assert c1.status_code == 200
    b1 = c1.json()
    assert b1["model_source"] == "base"
    assert b1["model_name"] == "dcr_nexus_classification_base"
    assert b1["total_rows"] == 40
    assert b1["resolved_columns"]["tenure"] == "tenure_months"
    assert b1["resolved_columns"]["MonthlyCharges"] == "monthly_amount"
    assert b1["resolved_columns"]["Contract"] == "plan"
    assert len(b1["top_predictions"]) == 5

    # 4. Retrain workspace classifier
    retrain = clf_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/ml/retrain",
        json={"task": "classification", "target_col": "churn"},
        headers=h_a,
    )
    assert retrain.status_code == 202
    run_id = retrain.json()["id"]

    run_status = clf_client.get(f"/api/v1/workspaces/{ws_a}/ml/training-runs/{run_id}", headers=h_a)
    assert run_status.status_code == 200
    assert run_status.json()["task"] == "classification"
    assert run_status.json()["status"] == "completed"
    assert run_status.json()["promoted"] is True
    assert run_status.json()["metrics"]["roc_auc"] >= 0.5

    # 5. Model status & classify now route to workspace model
    st1 = clf_client.get(f"/api/v1/workspaces/{ws_a}/ml/classification/model-status", headers=h_a).json()
    assert st1["active_model_source"] == "workspace"
    assert st1["has_workspace_model"] is True

    c2 = clf_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/classify",
        json={"top_k": 5},
        headers=h_a,
    )
    assert c2.status_code == 200
    assert c2.json()["model_source"] == "workspace"

    # Cross-tenant isolation & UsageRecord
    assert clf_client.get(f"/api/v1/workspaces/{ws_b}/ml/classification/model-status", headers=h_b).json()["active_model_source"] == "base"
    assert clf_client.post(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/classify", json={}, headers=h_b).status_code == 403

    usage = clf_client.get(f"/api/v1/workspaces/{ws_a}/usage", headers=h_a).json()
    event_types = {r["event_type"] for r in usage["records"]}
    assert "ml_classify" in event_types
    assert "ml_retrain" in event_types
