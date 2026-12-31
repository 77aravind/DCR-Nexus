"""Live Groq LLM, DSPy, and end-to-end PostgreSQL + DCR verification (no mocks)."""

from __future__ import annotations

import os
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.core.config import ensure_dcr_engine_on_path
from backend.db.session import create_db_engine, create_session_factory, get_database_url, set_rls_tenant_context
from backend.main import create_app
from backend.services.tenant_dcr_registry import TenantDCRRegistry

ensure_dcr_engine_on_path()

from config.settings import Settings, get_settings  # noqa: E402
from llm.client import LLMClient  # noqa: E402
from optimization.dspy_optimizer import DSPyContextOptimizer  # noqa: E402
from reranking.reranker import RerankedHit  # noqa: E402


def _require_live_env() -> Settings:
    load_dotenv(".env", override=True)
    if not (os.getenv("LLM_API_KEY") or "").strip():
        pytest.skip("LLM_API_KEY not configured in .env")
    if not get_database_url().startswith("postgresql"):
        pytest.skip("Live PostgreSQL DATABASE_URL not configured in .env")
    return get_settings()


@pytest.mark.external
def test_live_groq_llm_client():
    settings = _require_live_env()
    client = LLMClient(llm_settings=settings.llm, pricing=settings.pricing)
    resp = client.complete(
        system="You are a concise assistant. Reply in one short sentence.",
        user="What is 2 + 2?",
        max_tokens=256,
        temperature=0.0,
    )
    assert resp.answer.strip()
    assert "4" in resp.answer
    assert resp.prompt_tokens > 0
    assert resp.completion_tokens > 0
    assert resp.total_tokens == resp.prompt_tokens + resp.completion_tokens
    assert resp.latency_ms > 0


@pytest.mark.external
def test_live_dspy_optimizer_with_groq():
    settings = _require_live_env()
    optimizer = DSPyContextOptimizer(settings=settings)
    hits = [
        RerankedHit(
            chunk_id="c1",
            text="DCR Nexus uses PostgreSQL Row-Level Security to isolate tenant workspaces.",
            metadata={"doc_id": "d1", "source_title": "Security"},
            cross_encoder_score=5.2,
            new_rank=1,
            original_score=0.9,
            original_rank=1,
        )
    ]
    res = optimizer.optimize("How does DCR Nexus isolate tenant workspaces?", hits)
    assert res.optimized_context.strip()


@pytest.mark.external
def test_live_end_to_end_workspace_dcr_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = _require_live_env()
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")

    base = Settings()
    isolated_base = replace(
        base,
        paths=replace(
            base.paths,
            chroma_dir=tmp_path / "chroma",
            cache_dir=tmp_path / "cache",
        ),
        vector_store=replace(base.vector_store, persist=False),
    )
    registry = TenantDCRRegistry(base_settings=isolated_base)
    app = create_app(tenant_dcr_registry=registry)

    email = f"live-ai-{uuid.uuid4().hex[:8]}@example.com"
    slug = f"live-ai-{uuid.uuid4().hex[:8]}"
    user_id = None
    org_id = None
    ws_id = None

    try:
        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "StrongPassword123!", "full_name": "Live AI Verifier"},
            )
            assert reg.status_code == 201
            user_id = uuid.UUID(reg.json()["user"]["id"])
            headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

            org = client.post(
                "/api/v1/organizations",
                json={"name": "Live AI Org", "slug": slug},
                headers=headers,
            )
            assert org.status_code == 201
            org_id = uuid.UUID(org.json()["id"])

            ws = client.post(
                f"/api/v1/organizations/{org_id}/workspaces",
                json={"name": "Live AI WS", "slug": "live-ws"},
                headers=headers,
            )
            assert ws.status_code == 201
            ws_id = uuid.UUID(ws.json()["id"])

            ing = client.post(
                f"/api/v1/workspaces/{ws_id}/ingestion",
                json={
                    "documents": [
                        {
                            "doc_id": "live-doc-1",
                            "title": "DCR Nexus Architecture",
                            "content": (
                                "DCR Nexus combines hybrid BM25 and dense retrieval with Cross-Encoder "
                                "reranking (ms-marco-MiniLM-L-6-v2) and query-aware context compression "
                                "on top of PostgreSQL multi-tenant isolation."
                            ),
                        }
                    ],
                    "sync_dense": True,
                },
                headers=headers,
            )
            assert ing.status_code == 201
            assert ing.json()["chunks_produced"] >= 1

            q_res = client.post(
                f"/api/v1/workspaces/{ws_id}/query",
                json={
                    "query": "Which reranking model does DCR Nexus use?",
                    "sync_ingest": False,
                    "max_tokens": 256,
                },
                headers=headers,
            )
            assert q_res.status_code == 200
            body = q_res.json()
            assert body["answer"].strip()
            assert body["provider"] == "groq"
            assert body["tokens"]["total_tokens"] > 0
            assert len(body["evidence"]) >= 1
            assert body["evidence"][0]["doc_id"] == "live-doc-1"

            usage = client.get(f"/api/v1/workspaces/{ws_id}/usage", headers=headers)
            assert usage.status_code == 200
            assert usage.json()["total_tokens"] == body["tokens"]["total_tokens"]
    finally:
        if org_id is not None or user_id is not None:
            engine = create_db_engine(get_database_url())
            factory = create_session_factory(engine)
            with factory() as db:
                if org_id is not None:
                    set_rls_tenant_context(db, org_id)
                    db.execute(text("DELETE FROM usage_records WHERE organization_id = :o"), {"o": org_id})
                    db.execute(text("DELETE FROM documents WHERE organization_id = :o"), {"o": org_id})
                    if ws_id is not None:
                        db.execute(text("DELETE FROM workspace_members WHERE workspace_id = :w"), {"w": ws_id})
                    db.execute(text("DELETE FROM workspaces WHERE organization_id = :o"), {"o": org_id})
                    db.execute(text("DELETE FROM audit_logs WHERE organization_id = :o"), {"o": org_id})
                    db.execute(text("DELETE FROM organization_members WHERE organization_id = :o"), {"o": org_id})
                    db.execute(text("DELETE FROM organizations WHERE id = :o"), {"o": org_id})
                if user_id is not None:
                    db.execute(text("DELETE FROM audit_logs WHERE actor_user_id = :u"), {"u": user_id})
                    db.execute(text("DELETE FROM user_sessions WHERE user_id = :u"), {"u": user_id})
                    db.execute(text("DELETE FROM user_credentials WHERE user_id = :u"), {"u": user_id})
                    db.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})
                db.commit()
            engine.dispose()
