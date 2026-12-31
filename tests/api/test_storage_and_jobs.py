"""Milestone 1 tests: Object storage, upload validation, Celery config, and IngestionJob API."""

from __future__ import annotations

import io
import uuid
from pathlib import Path
from typing import Generator

import pytest
from alembic import command
from alembic.config import Config
from fastapi import UploadFile
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from backend.core.config import BackendSettings
from backend.core.errors import InvalidInputError, UnsupportedInputError
from backend.db.models import IngestionJob, Organization, User, Workspace
from backend.db.seed import seed_rbac
from backend.db.session import create_db_engine, create_session_factory, get_db
from backend.main import create_app
from backend.services.storage_service import (
    DOCUMENT_EXTENSIONS,
    LocalObjectStorage,
    S3ObjectStorage,
    build_tenant_object_key,
    stream_upload_with_validation,
)
from backend.workers.celery_app import create_celery_app


@pytest.mark.unit
def test_tenant_object_key_and_local_storage(tmp_path: Path):
    org_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    res_id = uuid.uuid4()

    key = build_tenant_object_key(
        organization_id=org_id,
        workspace_id=ws_id,
        kind="documents/raw",
        resource_id=res_id,
        filename="../../secret report (final).pdf",
    )
    assert key.startswith(f"orgs/{org_id}/workspaces/{ws_id}/documents/raw/{res_id}/")
    assert ".." not in key

    store = LocalObjectStorage(tmp_path)
    store.put_bytes(key, b"%PDF-1.4 test")
    assert store.get_bytes(key) == b"%PDF-1.4 test"
    store.delete_object(key)
    with pytest.raises(FileNotFoundError):
        store.get_bytes(key)

    with pytest.raises(InvalidInputError):
        store.get_bytes("../../escape.txt")


@pytest.mark.unit
def test_s3_storage_client_initialization():
    cfg = BackendSettings(
        storage_backend="s3",
        s3_endpoint_url="http://localhost:9000",
        s3_access_key="minioadmin",
        s3_secret_key="minioadmin",
        s3_bucket="dcr-nexus-data",
    )
    s3 = S3ObjectStorage(cfg)
    assert s3.bucket_name == "dcr-nexus-data"
    assert s3._client.meta.endpoint_url == "http://localhost:9000"


@pytest.mark.unit
@pytest.mark.anyio
async def test_stream_upload_validation():
    # Valid PDF header
    good = UploadFile(filename="report.pdf", file=io.BytesIO(b"%PDF-1.7\ncontent"))
    validated = await stream_upload_with_validation(good, allowed_extensions=DOCUMENT_EXTENSIONS, max_size_mb=1)
    assert validated.extension == ".pdf"
    assert validated.size_bytes > 0
    validated.temp_file.close()

    # Spoofed PDF extension with non-PDF bytes -> UnsupportedInputError
    bad_sig = UploadFile(filename="fake.pdf", file=io.BytesIO(b"<html>not a pdf</html>"))
    with pytest.raises(UnsupportedInputError):
        await stream_upload_with_validation(bad_sig, allowed_extensions=DOCUMENT_EXTENSIONS, max_size_mb=1)

    # Disallowed extension
    bad_ext = UploadFile(filename="script.exe", file=io.BytesIO(b"MZ"))
    with pytest.raises(UnsupportedInputError):
        await stream_upload_with_validation(bad_ext, allowed_extensions=DOCUMENT_EXTENSIONS, max_size_mb=1)


@pytest.mark.unit
def test_celery_app_configuration(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    app = create_celery_app()
    assert app.conf.task_always_eager is True
    assert app.conf.task_acks_late is True


@pytest.mark.integration
def test_ingestion_jobs_api_and_migration_0003(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "m1_jobs.sqlite3"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-unit-tests-only")

    command.upgrade(Config("alembic.ini"), "head")
    engine = create_db_engine(db_url)
    inspector = inspect(engine)
    assert "ingestion_jobs" in set(inspector.get_table_names())
    doc_cols = {c["name"] for c in inspector.get_columns("documents")}
    ds_cols = {c["name"] for c in inspector.get_columns("datasets")}
    assert {"storage_bucket", "storage_key", "processing_status"}.issubset(doc_cols)
    assert {"normalized_storage_key", "preview_json", "cleaning_summary_json"}.issubset(ds_cols)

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
        reg_a = client.post(
            "/api/v1/auth/register",
            json={"email": "a@m1.com", "password": "StrongPassword123!", "full_name": "A"},
        ).json()
        reg_b = client.post(
            "/api/v1/auth/register",
            json={"email": "b@m1.com", "password": "StrongPassword123!", "full_name": "B"},
        ).json()
        h_a = {"Authorization": f"Bearer {reg_a['access_token']}"}
        h_b = {"Authorization": f"Bearer {reg_b['access_token']}"}

        org_a = client.post("/api/v1/organizations", json={"name": "Org A", "slug": "org-a-m1"}, headers=h_a).json()
        ws_a = client.post(
            f"/api/v1/organizations/{org_a['id']}/workspaces",
            json={"name": "WS A", "slug": "ws-a"},
            headers=h_a,
        ).json()

        with factory() as db:
            job = IngestionJob(
                organization_id=uuid.UUID(org_a["id"]),
                workspace_id=uuid.UUID(ws_a["id"]),
                created_by=uuid.UUID(reg_a["user"]["id"]),
                resource_type="document",
                resource_id=uuid.uuid4(),
                status="queued",
                progress_pct=0,
                stage="queued",
            )
            db.add(job)
            db.commit()
            job_id = str(job.id)

        res_ok = client.get(f"/api/v1/workspaces/{ws_a['id']}/jobs/{job_id}", headers=h_a)
        assert res_ok.status_code == 200
        assert res_ok.json()["status"] == "queued"

        # Org B cannot view Org A's job
        assert client.get(f"/api/v1/workspaces/{ws_a['id']}/jobs/{job_id}", headers=h_b).status_code == 403

    engine.dispose()
