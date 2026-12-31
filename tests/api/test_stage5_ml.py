"""Stage 5 ML tests: forecast_base_v1 loading, column mapping, inference, retraining, and isolation."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Generator

import pandas as pd
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.db.seed import seed_rbac
from backend.db.session import create_db_engine, create_session_factory, get_db
from backend.main import create_app
from backend.services.forecast_pipeline import normalize_forecast_dataframe
from backend.workers.celery_app import celery_app


@pytest.fixture()
def ml_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "stage5_ml.sqlite3"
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


def _setup_tenant(client: TestClient, email: str, slug: str) -> tuple[dict, str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": slug},
    ).json()
    h = {"Authorization": f"Bearer {reg['access_token']}"}
    org = client.post("/api/v1/organizations", json={"name": slug, "slug": slug}, headers=h).json()
    ws = client.post(
        f"/api/v1/organizations/{org['id']}/workspaces",
        json={"name": "ML", "slug": "ml"},
        headers=h,
    ).json()
    return h, org["id"], ws["id"]


@pytest.mark.unit
def test_column_mapping_and_normalization():
    raw = pd.DataFrame(
        [
            {"order_date": "2026-01-01", "net_amount": 100.0},
            {"order_date": "2026-01-01", "net_amount": 50.0},
            {"order_date": "2026-01-02", "net_amount": 200.0},
        ]
    )
    norm = normalize_forecast_dataframe(
        raw,
        column_mapping={"date": "order_date", "sales": "net_amount"},
        freq="D",
    )
    assert norm.resolved_columns["date"] == "order_date"
    assert norm.resolved_columns["sales"] == "net_amount"
    assert len(norm.df) == 2
    assert float(norm.df.iloc[0]["sales"]) == 150.0
    assert int(norm.df.iloc[0]["store_nbr"]) == 0
    assert norm.df.iloc[0]["family"] == "default"


@pytest.mark.integration
def test_forecast_base_routing_retraining_usage_and_isolation(ml_client: TestClient):
    h_a, org_a, ws_a = _setup_tenant(ml_client, "a@ml.com", "org-a-ml")
    h_b, _, ws_b = _setup_tenant(ml_client, "b@ml.com", "org-b-ml")

    # 1. Cold start -> defaults to base model (dcr_nexus_forecast_base)
    status_0 = ml_client.get(f"/api/v1/workspaces/{ws_a}/ml/forecast/model-status", headers=h_a)
    assert status_0.status_code == 200
    assert status_0.json()["active_model_source"] == "base"
    assert status_0.json()["base_model_name"] == "dcr_nexus_forecast_base"
    assert status_0.json()["has_workspace_model"] is False

    # 2. Upload 60-day company dataset with custom column names (order_date, net_amount)
    start = date(2026, 1, 1)
    rows = ["order_date,net_amount"]
    for i in range(60):
        d = (start + timedelta(days=i)).isoformat()
        val = 500.0 + (i * 5.0) + (25.0 if (i % 7) in (5, 6) else 0.0)
        rows.append(f"{d},{val:.2f}")
    csv_bytes = "\n".join(rows).encode("utf-8")

    up = ml_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/datasets",
        files={"file": ("orders.csv", csv_bytes, "text/csv")},
        data={"name": "Daily Orders"},
        headers=h_a,
    )
    assert up.status_code == 202
    ds_id = up.json()["dataset_id"]

    # 3. Forecast using base model with explicit column_mapping
    fc1 = ml_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/forecast",
        json={
            "horizon": 7,
            "freq": "D",
            "column_mapping": {"date": "order_date", "sales": "net_amount"},
        },
        headers=h_a,
    )
    assert fc1.status_code == 200
    b1 = fc1.json()
    assert b1["model_source"] == "base"
    assert b1["model_name"] == "dcr_nexus_forecast_base"
    assert len(b1["predictions"]) == 7
    assert b1["resolved_columns"]["date"] == "order_date"
    assert b1["resolved_columns"]["sales"] == "net_amount"

    # 4. Trigger company-specific retraining (eager Celery)
    retrain = ml_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/ml/retrain",
        json={
            "freq": "D",
            "column_mapping": {"date": "order_date", "sales": "net_amount"},
            "min_history_periods": 35,
        },
        headers=h_a,
    )
    assert retrain.status_code == 202
    run_id = retrain.json()["id"]

    run_status = ml_client.get(f"/api/v1/workspaces/{ws_a}/ml/training-runs/{run_id}", headers=h_a)
    assert run_status.status_code == 200
    assert run_status.json()["status"] == "completed"
    assert run_status.json()["promoted"] is True
    assert "val_mae" in run_status.json()["metrics"]

    # 5. Model status now shows active workspace model, and auto-routing uses workspace model
    status_1 = ml_client.get(f"/api/v1/workspaces/{ws_a}/ml/forecast/model-status", headers=h_a).json()
    assert status_1["active_model_source"] == "workspace"
    assert status_1["has_workspace_model"] is True

    fc2 = ml_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/forecast",
        json={"horizon": 5, "column_mapping": {"date": "order_date", "sales": "net_amount"}},
        headers=h_a,
    )
    assert fc2.status_code == 200
    assert fc2.json()["model_source"] == "workspace"
    assert len(fc2.json()["predictions"]) == 5

    # Org B still sees base model in its own workspace and gets 403 on Org A's endpoints
    assert ml_client.get(f"/api/v1/workspaces/{ws_b}/ml/forecast/model-status", headers=h_b).json()["active_model_source"] == "base"
    assert ml_client.post(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/forecast", json={"horizon": 5}, headers=h_b).status_code == 403
    assert ml_client.get(f"/api/v1/workspaces/{ws_a}/ml/training-runs/{run_id}", headers=h_b).status_code == 403

    # UsageRecord attribution verified
    usage = ml_client.get(f"/api/v1/workspaces/{ws_a}/usage", headers=h_a).json()
    event_types = {r["event_type"] for r in usage["records"]}
    assert "ml_forecast" in event_types
    assert "ml_retrain" in event_types
