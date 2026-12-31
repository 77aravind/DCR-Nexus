"""Milestone 3 tests: PDF, DOCX, PPTX, TXT, and MD document upload, extraction, and DCR retrieval."""

from __future__ import annotations

import io
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Generator, List

import numpy as np
import pytest
from alembic import command
from alembic.config import Config
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pptx import Presentation
from pypdf import PdfWriter
from sqlalchemy.orm import Session

from backend.api.dependencies import set_default_tenant_registry
from backend.core.config import ensure_dcr_engine_on_path
from backend.db.seed import seed_rbac
from backend.db.session import create_db_engine, create_session_factory, get_db
from backend.main import create_app
from backend.services.dcr_service import DCRService
from backend.services.document_ingestion_service import extract_document_content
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
        return "offline-m3-encoder"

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
def doc_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "m3_docs.sqlite3"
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
        yield client
    set_default_tenant_registry(None)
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
        json={"name": "Docs", "slug": "docs"},
        headers=h,
    ).json()
    return h, ws["id"]


@pytest.mark.unit
def test_pdf_writer_and_extractors_unit():
    # Verify PDF extractor handles valid PDF structure cleanly
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    from backend.core.errors import InvalidInputError

    with pytest.raises(InvalidInputError):
        extract_document_content(buf.getvalue(), extension=".pdf")


@pytest.mark.integration
def test_docx_pptx_txt_md_upload_and_dcr_retrieval(doc_client: TestClient):
    h_a, ws_a = _setup_tenant(doc_client, "a@m3.com", "org-a-m3")
    h_b, ws_b = _setup_tenant(doc_client, "b@m3.com", "org-b-m3")

    # 1. DOCX with paragraph + table (>= 120 chars for chunker)
    docx_doc = DocxDocument()
    docx_doc.add_paragraph(
        "DCR Nexus Enterprise Policy: All quarterly financial audits must be verified "
        "against PostgreSQL ledger records and signed off by the controller."
    )
    tbl = docx_doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Region"
    tbl.cell(0, 1).text = "Target"
    tbl.cell(1, 0).text = "EMEA"
    tbl.cell(1, 1).text = "$12M"
    docx_buf = io.BytesIO()
    docx_doc.save(docx_buf)

    up_docx = doc_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/documents",
        files={
            "file": (
                "policy.docx",
                docx_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=h_a,
    )
    assert up_docx.status_code == 202
    job_docx = doc_client.get(f"/api/v1/workspaces/{ws_a}/jobs/{up_docx.json()['job_id']}", headers=h_a).json()
    assert job_docx["status"] == "completed"

    # 2. PPTX with slide text + table
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    tb = slide.shapes.add_textbox(0, 0, 5000000, 1000000)
    tb.text_frame.text = (
        "Q4 Executive Board Deck: Cloud infrastructure migration reduced latency by 42 percent "
        "across all multi-tenant analytics workspaces."
    )
    pptx_buf = io.BytesIO()
    prs.save(pptx_buf)

    up_pptx = doc_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/documents",
        files={
            "file": (
                "board.pptx",
                pptx_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
        },
        headers=h_a,
    )
    assert up_pptx.status_code == 202

    # 3. Markdown & TXT
    md_bytes = (
        "# Deployment Guide\n\n"
        "DCR Nexus uses MinIO for local S3-compatible object storage and Redis with Celery "
        "for asynchronous document and dataset ingestion pipelines.\n"
    ).encode("utf-8")
    up_md = doc_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/documents",
        files={"file": ("guide.md", md_bytes, "text/markdown")},
        headers=h_a,
    )
    assert up_md.status_code == 202

    txt_bytes = (
        "Compliance Notice: Tenant isolation is enforced at both the FastAPI RBAC layer "
        "and PostgreSQL Row-Level Security policies for every workspace.\n"
    ).encode("utf-8")
    up_txt = doc_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/documents",
        files={"file": ("notice.txt", txt_bytes, "text/plain")},
        headers=h_a,
    )
    assert up_txt.status_code == 202

    # 4. Retrieve from Org A workspace -> finds DOCX & MD content
    ret_a = doc_client.post(
        f"/api/v1/workspaces/{ws_a}/retrieval",
        json={"query": "PostgreSQL ledger EMEA financial audits", "mode": "hybrid", "top_k": 5},
        headers=h_a,
    )
    assert ret_a.status_code == 200
    assert ret_a.json()["total_hits"] >= 1
    assert any("EMEA" in h["text"] or "ledger" in h["text"] for h in ret_a.json()["hits"])

    # 5. Org B sees 0 hits in its own workspace and 403 on Org A's workspace
    ret_b = doc_client.post(
        f"/api/v1/workspaces/{ws_b}/retrieval",
        json={"query": "PostgreSQL ledger EMEA", "mode": "hybrid"},
        headers=h_b,
    )
    assert ret_b.status_code == 200
    assert ret_b.json()["total_hits"] == 0
    assert (
        doc_client.post(
            f"/api/v1/workspaces/{ws_a}/retrieval",
            json={"query": "ledger"},
            headers=h_b,
        ).status_code
        == 403
    )
