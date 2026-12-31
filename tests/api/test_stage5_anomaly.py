"""Stage 5 Anomaly Detection tests: anomaly_base_v1, normalization, retraining, and isolation."""

from __future__ import annotations

from datetime import date, timedelta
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
def anom_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "stage5_anomaly.sqlite3"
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
        json={"name": "Anomaly", "slug": "anomaly"},
        headers=h,
    ).json()
    return h, ws["id"]


@pytest.mark.integration
def test_anomaly_base_routing_retraining_usage_and_isolation(anom_client: TestClient):
    h_a, ws_a = _setup_tenant(anom_client, "a@anom.com", "org-a-anom")
    h_b, ws_b = _setup_tenant(anom_client, "b@anom.com", "org-b-anom")

    # 1. Cold start -> base model dcr_nexus_anomaly_base
    st0 = anom_client.get(f"/api/v1/workspaces/{ws_a}/ml/anomaly/model-status", headers=h_a)
    assert st0.status_code == 200
    assert st0.json()["active_model_source"] == "base"
    assert st0.json()["base_model_name"] == "dcr_nexus_anomaly_base"
    assert st0.json()["has_workspace_model"] is False

    # 2. Upload 45-row transaction dataset with custom columns (order_date, net_amount) + 1 spike
    start = date(2026, 1, 1)
    rows = ["order_date,net_amount"]
    for i in range(45):
        d = (start + timedelta(days=i)).isoformat()
        amt = 99999.0 if i == 25 else 100.0 + (i % 5) * 3.0
        rows.append(f"{d},{amt:.2f}")
    csv_bytes = "\n".join(rows).encode("utf-8")

    up = anom_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/datasets",
        files={"file": ("txns.csv", csv_bytes, "text/csv")},
        data={"name": "Transactions"},
        headers=h_a,
    )
    assert up.status_code == 202
    ds_id = up.json()["dataset_id"]

    # 3. Anomaly detection using base model
    det1 = anom_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/anomaly-detect",
        json={"column_mapping": {"time": "order_date", "amount": "net_amount"}, "top_k": 5},
        headers=h_a,
    )
    assert det1.status_code == 200
    b1 = det1.json()
    assert b1["model_source"] == "base"
    assert b1["model_name"] == "dcr_nexus_anomaly_base"
    assert b1["score_direction"] == "higher_is_more_anomalous"
    assert b1["total_rows"] == 45
    assert b1["resolved_columns"]["amount"] == "net_amount"
    assert b1["resolved_columns"]["time"] == "order_date"
    assert len(b1["top_anomalies"]) == 5

    # 4. Trigger workspace anomaly retraining
    retrain = anom_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/ml/retrain",
        json={
            "task": "anomaly",
            "column_mapping": {"time": "order_date", "amount": "net_amount"},
            "contamination": 0.05,
        },
        headers=h_a,
    )
    assert retrain.status_code == 202
    run_id = retrain.json()["id"]

    run_status = anom_client.get(f"/api/v1/workspaces/{ws_a}/ml/training-runs/{run_id}", headers=h_a)
    assert run_status.status_code == 200
    assert run_status.json()["task"] == "anomaly"
    assert run_status.json()["status"] == "completed"
    assert run_status.json()["promoted"] is True

    # 5. Model status now routes to workspace anomaly model
    st1 = anom_client.get(f"/api/v1/workspaces/{ws_a}/ml/anomaly/model-status", headers=h_a).json()
    assert st1["active_model_source"] == "workspace"
    assert st1["has_workspace_model"] is True

    det2 = anom_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/anomaly-detect",
        json={"column_mapping": {"time": "order_date", "amount": "net_amount"}, "top_k": 5},
        headers=h_a,
    )
    assert det2.status_code == 200
    assert det2.json()["model_source"] == "workspace"

    # Cross-tenant isolation & UsageRecord
    assert anom_client.get(f"/api/v1/workspaces/{ws_b}/ml/anomaly/model-status", headers=h_b).json()["active_model_source"] == "base"
    assert anom_client.post(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/anomaly-detect", json={}, headers=h_b).status_code == 403

    usage = anom_client.get(f"/api/v1/workspaces/{ws_a}/usage", headers=h_a).json()
    event_types = {r["event_type"] for r in usage["records"]}
    assert "ml_anomaly" in event_types
    assert "ml_retrain" in event_types
