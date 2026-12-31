"""Stage 5 Clustering / Segmentation tests: clustering_base_v1, normalization, retraining, and isolation."""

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
def cluster_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "stage5_cluster.sqlite3"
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
        json={"name": "Clustering", "slug": "cluster"},
        headers=h,
    ).json()
    return h, ws["id"]


@pytest.mark.integration
def test_clustering_base_routing_retraining_usage_and_isolation(cluster_client: TestClient):
    h_a, ws_a = _setup_tenant(cluster_client, "a@cluster.com", "org-a-cluster")
    h_b, ws_b = _setup_tenant(cluster_client, "b@cluster.com", "org-b-cluster")

    # 1. Cold start -> base model dcr_nexus_clustering_base
    st0 = cluster_client.get(f"/api/v1/workspaces/{ws_a}/ml/clustering/model-status", headers=h_a)
    assert st0.status_code == 200
    assert st0.json()["active_model_source"] == "base"
    assert st0.json()["base_model_name"] == "dcr_nexus_clustering_base"
    assert st0.json()["has_workspace_model"] is False

    # 2. Upload 45-row customer dataset with company column aliases
    rows = ["customer_age,purchase_amount,rating,order_count,product_category,subscription,discount_code"]
    for i in range(45):
        grp = i % 3
        age = 22 + grp * 15 + (i % 5)
        amt = 35.0 + grp * 45.0 + (i % 7)
        rating = 3.2 + grp * 0.6
        orders = 3 + grp * 12 + (i % 4)
        cat = ["Clothing", "Electronics", "Accessories"][grp]
        sub = "Yes" if grp >= 1 else "No"
        disc = "Yes" if grp == 2 else "No"
        rows.append(f"{age},{amt:.2f},{rating:.1f},{orders},{cat},{sub},{disc}")
    csv_bytes = "\n".join(rows).encode("utf-8")

    up = cluster_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/datasets",
        files={"file": ("segments.csv", csv_bytes, "text/csv")},
        data={"name": "Customer Segments"},
        headers=h_a,
    )
    assert up.status_code == 202, up.text
    ds_id = up.json()["dataset_id"]

    # 3. Base model segmentation
    seg1 = cluster_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/segment",
        json={"top_k": 20},
        headers=h_a,
    )
    assert seg1.status_code == 200, seg1.text
    body1 = seg1.json()
    assert body1["model_source"] == "base"
    assert body1["model_name"] == "dcr_nexus_clustering_base"
    assert body1["n_clusters"] == 6
    assert body1["total_rows"] == 45
    assert len(body1["clusters"]) >= 1
    assert len(body1["assignments"]) == 20
    assert body1["resolved_columns"]

    # 4. Workspace clustering retraining & promotion
    rt = cluster_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/ml/retrain",
        json={"task": "clustering"},
        headers=h_a,
    )
    assert rt.status_code == 202, rt.text
    run_id = rt.json()["id"]

    run_resp = cluster_client.get(f"/api/v1/workspaces/{ws_a}/ml/training-runs/{run_id}", headers=h_a)
    assert run_resp.status_code == 200
    assert run_resp.json()["status"] == "completed"
    assert run_resp.json()["promoted"] is True
    assert run_resp.json()["task"] == "clustering"

    # 5. Model status & subsequent segmentation now route to workspace model
    st1 = cluster_client.get(f"/api/v1/workspaces/{ws_a}/ml/clustering/model-status", headers=h_a)
    assert st1.status_code == 200
    assert st1.json()["active_model_source"] == "workspace"
    assert st1.json()["has_workspace_model"] is True

    seg2 = cluster_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/segment",
        json={"top_k": 15},
        headers=h_a,
    )
    assert seg2.status_code == 200
    assert seg2.json()["model_source"] == "workspace"
    assert len(seg2.json()["assignments"]) == 15

    # 6. UsageRecord attribution
    usage_resp = cluster_client.get(f"/api/v1/workspaces/{ws_a}/usage", headers=h_a)
    assert usage_resp.status_code == 200
    events = {item["event_type"] for item in usage_resp.json()["records"]}
    assert "ml_cluster" in events
    assert "ml_retrain" in events

    # 7. Cross-tenant 403 isolation
    assert (
        cluster_client.get(f"/api/v1/workspaces/{ws_a}/ml/clustering/model-status", headers=h_b).status_code
        == 403
    )
    assert (
        cluster_client.post(
            f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/segment",
            json={},
            headers=h_b,
        ).status_code
        == 403
    )
    assert (
        cluster_client.post(
            f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/ml/retrain",
            json={"task": "clustering"},
            headers=h_b,
        ).status_code
        == 403
    )
    assert (
        cluster_client.get(f"/api/v1/workspaces/{ws_a}/ml/training-runs/{run_id}", headers=h_b).status_code
        == 403
    )
