"""Milestone 4 tests: Dataset & Document lifecycle (archive, restore, delete, Chroma purge, download URL)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path
from typing import Generator, List

import numpy as np
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.api.dependencies import set_default_tenant_registry
from backend.core.config import ensure_dcr_engine_on_path
from backend.db.seed import seed_rbac
from backend.db.session import create_db_engine, create_session_factory, get_db
from backend.main import create_app
from backend.services.dcr_service import DCRService
from backend.services.tenant_dcr_registry import TenantDCRRegistry
from backend.workers.celery_app import celery_app

ensure_dcr_engine_on_path()

from config.settings import Settings  # noqa: E402
from ingestion.pipeline import IngestionPipeline  # noqa: E402
from retrieval.dense import DenseRetriever  # noqa: E402
from vector_store.chroma_store import ChromaKnowledgeStore  # noqa: E402
from vector_store.embedding_functions import DeterministicHashEmbedding  # noqa: E402


class _OfflineEncoder:
    @property
    def name(self) -> str:
        return "offline-m4-encoder"

    def encode(self, texts: List[str]) -> np.ndarray:
        vecs = np.zeros((len(texts), 8), dtype=np.float32)
        for i, t in enumerate(texts):
            for ch in t.lower():
                vecs[i, ord(ch) % 8] += 1.0
            norm = np.linalg.norm(vecs[i])
            if norm > 0:
                vecs[i] /= norm
        return vecs


@pytest.fixture()
def lifecycle_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "m4_lifecycle.sqlite3"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-unit-tests-only")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    storage_dir = tmp_path / "obj_store"
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(storage_dir))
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

    base = Settings()
    base_settings = replace(
        base,
        paths=replace(base.paths, chroma_dir=tmp_path / "chroma", cache_dir=tmp_path / "cache"),
        vector_store=replace(base.vector_store, persist=False),
    )

    def build_svc(org_id: uuid.UUID, ws_id: uuid.UUID, ts: Settings) -> DCRService:
        store = ChromaKnowledgeStore(
            persist_dir=ts.paths.chroma_dir,
            collection_name=ts.vector_store.collection_name,
            distance_metric="cosine",
            embedding_fn=DeterministicHashEmbedding(32),
            persist=False,
        )
        pipeline = IngestionPipeline(
            settings=ts,
            store=store,
            dense=DenseRetriever(settings=ts, encoder=_OfflineEncoder()),
        )
        return DCRService(settings=ts, ingestion_pipeline=pipeline)

    registry = TenantDCRRegistry(base_settings=base_settings, service_factory=build_svc)
    set_default_tenant_registry(registry)

    app = create_app(tenant_dcr_registry=registry)
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, registry, storage_dir
    set_default_tenant_registry(None)
    engine.dispose()


@pytest.mark.integration
def test_document_and_dataset_lifecycle_and_chroma_purge(lifecycle_env):
    client, registry, storage_dir = lifecycle_env

    reg = client.post(
        "/api/v1/auth/register",
        json={"email": "owner@m4.com", "password": "StrongPassword123!", "full_name": "Owner"},
    ).json()
    h = {"Authorization": f"Bearer {reg['access_token']}"}
    org = client.post("/api/v1/organizations", json={"name": "Org M4", "slug": "org-m4"}, headers=h).json()
    ws = client.post(
        f"/api/v1/organizations/{org['id']}/workspaces",
        json={"name": "WS M4", "slug": "ws-m4"},
        headers=h,
    ).json()
    ws_id = ws["id"]

    # 1. Upload document
    doc_bytes = (
        "Lifecycle Verification Document: Unique keyword xylophone-quantum-991 is stored "
        "in Chroma, BM25, and Dense indices for tenant lifecycle testing.\n"
    ).encode("utf-8")
    up_doc = client.post(
        f"/api/v1/workspaces/{ws_id}/uploads/documents",
        files={"file": ("lifecycle.txt", doc_bytes, "text/plain")},
        headers=h,
    )
    assert up_doc.status_code == 202
    doc_id = up_doc.json()["document_id"]

    # Download URL works
    dl = client.get(f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/download-url", headers=h)
    assert dl.status_code == 200
    assert "lifecycle.txt" in dl.json()["download_url"]

    # Retrieval finds it
    ret1 = client.post(
        f"/api/v1/workspaces/{ws_id}/retrieval",
        json={"query": "xylophone-quantum-991", "mode": "hybrid"},
        headers=h,
    )
    assert ret1.json()["total_hits"] == 1

    # Archive & Restore document
    arch = client.post(f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/archive", headers=h)
    assert arch.status_code == 200
    assert arch.json()["status"] == "archived"
    assert client.get(f"/api/v1/workspaces/{ws_id}/documents", headers=h).json() == []

    rest = client.post(f"/api/v1/workspaces/{ws_id}/documents/{doc_id}/restore", headers=h)
    assert rest.status_code == 200
    assert rest.json()["status"] == "active"

    # Delete document -> purges Chroma, BM25, Dense, and stored files
    dele = client.delete(f"/api/v1/workspaces/{ws_id}/documents/{doc_id}", headers=h)
    assert dele.status_code == 204

    svc = registry.get_service(uuid.UUID(org["id"]), uuid.UUID(ws_id))
    assert svc.ingestion_pipeline.store.count() == 0
    assert svc.ingestion_pipeline.bm25.index_size == 0
    assert svc.ingestion_pipeline.dense.index_size == 0

    # 2. Upload dataset, archive, restore, delete
    up_ds = client.post(
        f"/api/v1/workspaces/{ws_id}/uploads/datasets",
        files={"file": ("data.csv", b"col1,col2\n1,2\n", "text/csv")},
        headers=h,
    )
    assert up_ds.status_code == 202
    ds_id = up_ds.json()["dataset_id"]

    assert client.post(f"/api/v1/workspaces/{ws_id}/datasets/{ds_id}/archive", headers=h).json()["status"] == "archived"
    assert client.post(f"/api/v1/workspaces/{ws_id}/datasets/{ds_id}/restore", headers=h).json()["status"] == "active"
    assert client.delete(f"/api/v1/workspaces/{ws_id}/datasets/{ds_id}", headers=h).status_code == 204
    assert list(storage_dir.rglob("*.*")) == []
