"""Stage 4 BI Analytics tests: KPIs, descriptive stats, trends, grouping, correlations, QA, and isolation."""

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
def bi_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "stage4_bi.sqlite3"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-unit-tests-only")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "obj_store"))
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
        json={"name": "BI", "slug": "bi"},
        headers=h,
    ).json()
    return h, ws["id"]


@pytest.mark.integration
def test_bi_analytics_suite_and_tenant_isolation(bi_client: TestClient):
    h_a, ws_a = _setup_tenant(bi_client, "a@bi.com", "org-a-bi")
    h_b, _ = _setup_tenant(bi_client, "b@bi.com", "org-b-bi")

    csv_data = (
        "date,region,revenue,units\n"
        "2026-01-15,North,1000,10\n"
        "2026-01-20,South,500,5\n"
        "2026-02-10,North,2000,20\n"
        "2026-02-18,South,1000,10\n"
    ).encode("utf-8")

    up = bi_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/datasets",
        files={"file": ("revenue.csv", csv_data, "text/csv")},
        data={"name": "Monthly Revenue"},
        headers=h_a,
    )
    assert up.status_code == 202
    ds_id = up.json()["dataset_id"]

    # 1. KPIs
    kpis = bi_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/analytics/kpis",
        json={
            "kpis": [
                {"name": "total_revenue", "column": "revenue", "aggregation": "sum"},
                {"name": "avg_units", "column": "units", "aggregation": "avg"},
                {"name": "north_revenue", "column": "revenue", "aggregation": "sum", "filter_column": "region", "filter_value": "North"},
            ]
        },
        headers=h_a,
    )
    assert kpis.status_code == 200
    res_map = {r["name"]: r["value"] for r in kpis.json()["results"]}
    assert res_map["total_revenue"] == 4500.0
    assert res_map["avg_units"] == 11.25
    assert res_map["north_revenue"] == 3000.0

    # 2. Descriptive summary
    summary = bi_client.get(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/analytics/summary", headers=h_a)
    assert summary.status_code == 200
    assert summary.json()["row_count"] == 4
    assert len(summary.json()["numeric_columns"]) == 2

    # 3. Trend (monthly)
    trend = bi_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/analytics/trend",
        json={"date_column": "date", "value_column": "revenue", "aggregation": "sum", "frequency": "M"},
        headers=h_a,
    )
    assert trend.status_code == 200
    pts = trend.json()["points"]
    assert len(pts) == 2
    assert pts[0]["value"] == 1500.0
    assert pts[1]["value"] == 3000.0
    assert pts[1]["pct_change_from_previous"] == 100.0

    # 4. Grouping & aggregation
    agg = bi_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/analytics/aggregate",
        json={
            "group_by": ["region"],
            "metrics": [{"name": "rev_sum", "column": "revenue", "aggregation": "sum"}],
        },
        headers=h_a,
    )
    assert agg.status_code == 200
    assert agg.json()["rows"][0]["region"] == "North"
    assert agg.json()["rows"][0]["rev_sum"] == 3000.0

    # 5. Correlation
    corr = bi_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/analytics/correlations",
        json={"method": "pearson"},
        headers=h_a,
    )
    assert corr.status_code == 200
    assert corr.json()["top_pairs"][0]["correlation"] == pytest.approx(1.0)

    # 6. Business question answering
    qa = bi_client.post(
        f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/analytics/ask",
        json={"question": "What is the total revenue by region?"},
        headers=h_a,
    )
    assert qa.status_code == 200
    assert "3000.0" in qa.json()["answer"]
    assert qa.json()["evidence"]["row_count"] == 4

    # 7. Cross-tenant isolation
    assert (
        bi_client.get(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/analytics/summary", headers=h_b).status_code
        == 403
    )
    assert (
        bi_client.post(
            f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/analytics/ask",
            json={"question": "total revenue"},
            headers=h_b,
        ).status_code
        == 403
    )
