"""Milestone 2 tests: CSV & Excel (.xlsx) upload, cleaning, schema, preview, and tenant isolation."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Generator

import openpyxl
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
def ds_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "m2_datasets.sqlite3"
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
def test_csv_and_xlsx_upload_cleaning_schema_preview_and_isolation(ds_client: TestClient):
    h_a, ws_a = _setup_tenant(ds_client, "a@m2.com", "org-a-m2")
    h_b, _ = _setup_tenant(ds_client, "b@m2.com", "org-b-m2")

    # 1. CSV with messy headers, empty row, whitespace, and NA string
    csv_bytes = (
        "  Region , Revenue , Notes \n"
        " North , 1200.5 ,  solid \n"
        " , , \n"
        " South , NA , pending \n"
    ).encode("utf-8")

    up_csv = ds_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/datasets",
        files={"file": ("sales.csv", csv_bytes, "text/csv")},
        data={"name": "Q1 Sales"},
        headers=h_a,
    )
    assert up_csv.status_code == 202
    ds_id = up_csv.json()["dataset_id"]
    job_id = up_csv.json()["job_id"]

    job = ds_client.get(f"/api/v1/workspaces/{ws_a}/jobs/{job_id}", headers=h_a).json()
    assert job["status"] == "completed"
    assert job["progress_pct"] == 100

    schema = ds_client.get(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/schema", headers=h_a).json()
    assert schema["row_count"] == 2
    assert schema["column_count"] == 3
    assert schema["cleaning_summary"]["empty_rows_dropped"] == 1
    col_names = [c["name"] for c in schema["schema"]["columns"]]
    assert col_names == ["Region", "Revenue", "Notes"]

    preview = ds_client.get(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/preview", headers=h_a).json()
    assert preview["preview"]["preview_row_count"] == 2
    assert preview["preview"]["rows"][0]["Region"] == "North"
    assert preview["preview"]["rows"][1]["Revenue"] is None

    # Cross-tenant preview/schema denied
    assert ds_client.get(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/preview", headers=h_b).status_code == 403
    assert ds_client.get(f"/api/v1/workspaces/{ws_a}/datasets/{ds_id}/schema", headers=h_b).status_code == 403

    # 2. Excel (.xlsx) upload
    wb = openpyxl.Workbook()
    ws_xl = wb.active
    ws_xl.title = "Metrics"
    ws_xl.append(["Month", "Units"])
    ws_xl.append(["Jan", 100])
    ws_xl.append(["Feb", 150])
    xl_buf = io.BytesIO()
    wb.save(xl_buf)
    xl_buf.seek(0)

    up_xl = ds_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/datasets",
        files={
            "file": (
                "metrics.xlsx",
                xl_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=h_a,
    )
    assert up_xl.status_code == 202
    xl_ds_id = up_xl.json()["dataset_id"]
    xl_schema = ds_client.get(f"/api/v1/workspaces/{ws_a}/datasets/{xl_ds_id}/schema", headers=h_a).json()
    assert xl_schema["row_count"] == 2
    assert xl_schema["column_count"] == 2
