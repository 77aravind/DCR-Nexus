"""Stage 6 LangGraph Agent Orchestration tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Generator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.api.dependencies import get_dcr_service
from backend.db.seed import seed_rbac
from backend.db.session import create_db_engine, create_session_factory, get_db
from backend.main import create_app
from backend.schemas.query import LatencyMetrics, QueryResponse, TokenMetrics
from backend.schemas.retrieval import RetrievalHitSchema, RetrievalResponse
from backend.services.query_classifier import classify_query
from backend.workers.celery_app import celery_app


class _FakeDCRService:
    def retrieve(self, request, *, allowed_doc_ids_override=None):
        return RetrievalResponse(
            query=request.query,
            mode=request.mode,
            total_hits=1,
            reranked=True,
            hits=[
                RetrievalHitSchema(
                    chunk_id="c1",
                    doc_id="doc-1",
                    source_name="policy.pdf",
                    text="Enterprise retention policy requires 99.9% SLA.",
                    compressed_text="Enterprise retention policy requires 99.9% SLA." if request.compress else None,
                    compression_ratio=0.8 if request.compress else None,
                    rank=1,
                    retrieval_score=0.95,
                    rerank_score=0.98,
                )
            ],
            latency_ms={"retrieval_ms": 2.0, "reranking_ms": 1.0},
            compressed=bool(request.compress),
            compressed_context="Enterprise retention policy requires 99.9% SLA." if request.compress else None,
        )

    def query(self, request):
        return QueryResponse(
            query=request.query,
            answer="Legacy DCR answer.",
            model="fake-llm",
            provider="fake",
            finish_reason="stop",
            latency=LatencyMetrics(total_ms=5.0),
            tokens=TokenMetrics(
                input_tokens=10,
                output_tokens=5,
                total_tokens=15,
                raw_context_tokens=10,
                dspy_context_tokens=10,
                compressed_context_tokens=8,
                context_reduction_tokens=2,
            ),
        )


@pytest.fixture()
def stage6_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    db_path = tmp_path / "stage6.sqlite3"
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
    app.dependency_overrides[get_dcr_service] = lambda: _FakeDCRService()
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
        json={"name": "Stage6", "slug": "stage6"},
        headers=h,
    ).json()
    return h, ws["id"]


def test_query_classifier_single_and_multi_step():
    p_fc = classify_query("Forecast sales for the next 7 days")
    assert p_fc.intent == "forecast"
    assert p_fc.workflow_type == "single"
    assert p_fc.steps[0].params["horizon"] == 7

    p_multi = classify_query("According to the policy document, summarize revenue KPIs and forecast the next 14 days")
    assert p_multi.workflow_type == "multi_step"
    tools = [s.tool_name for s in p_multi.steps]
    assert "dcr_retrieve" in tools
    assert "bi_answer_question" in tools
    assert "ml_forecast" in tools


@pytest.mark.integration
def test_stage6_orchestration_all_engines_multistep_usage_and_isolation(stage6_client: TestClient):
    h_a, ws_a = _setup_tenant(stage6_client, "a@stage6.com", "org-a-s6")
    h_b, _ = _setup_tenant(stage6_client, "b@stage6.com", "org-b-s6")

    # 1. Backward compatibility: plain QueryRequest(query=...)
    r_legacy = stage6_client.post("/api/v1/query", json={"query": "What is DCR?"})
    assert r_legacy.status_code == 200
    assert r_legacy.json()["answer"] == "Legacy DCR answer."
    assert r_legacy.json()["intent"] is None

    # 2. Upload a 45-row dataset usable by BI + all 4 ML engines
    rows = ["date,sales,age,purchase_amount,review_rating,previous_purchases,category,subscription_status,discount_applied"]
    for i in range(45):
        day = f"2025-01-{(i % 28) + 1:02d}"
        sales = 100.0 + i * 2.5
        rows.append(f"{day},{sales:.2f},{25 + (i % 30)},{50 + i},{4.2},{3 + (i % 10)},Clothing,Yes,No")
    up = stage6_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/datasets",
        files={"file": ("biz.csv", "\n".join(rows).encode("utf-8"), "text/csv")},
        data={"name": "Biz Data"},
        headers=h_a,
    )
    assert up.status_code == 202
    ds_id = up.json()["dataset_id"]

    # 3. Single-intent RAG with token_budget compression
    r_rag = stage6_client.post(
        "/api/v1/query",
        json={"query": "Explain the retention policy document", "workspace_id": ws_a, "token_budget": 120, "task_hint": "rag"},
        headers=h_a,
    )
    assert r_rag.status_code == 200
    assert r_rag.json()["intent"] == "rag"
    assert r_rag.json()["verification_passed"] is True
    assert len(r_rag.json()["evidence"]) == 1

    # 4. Single-intent BI & all 4 ML engines
    for hint, expected_engine in [
        ("bi", "bi_analytics"),
        ("forecast", "ml_forecast"),
        ("anomaly", "ml_anomaly"),
        ("classification", "ml_classification"),
        ("clustering", "ml_clustering"),
    ]:
        r = stage6_client.post(
            "/api/v1/query",
            json={"query": f"Run {hint} analysis", "workspace_id": ws_a, "dataset_id": ds_id, "task_hint": hint},
            headers=h_a,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["intent"] == hint
        assert expected_engine in body["engines_used"]
        assert body["verification_passed"] is True

    # 5. Multi-step workflow (RAG + BI + Forecast)
    r_multi = stage6_client.post(
        "/api/v1/query",
        json={
            "query": "According to the policy document, summarize total revenue KPI and forecast the next 7 days",
            "workspace_id": ws_a,
            "dataset_id": ds_id,
            "token_budget": 150,
        },
        headers=h_a,
    )
    assert r_multi.status_code == 200, r_multi.text
    bm = r_multi.json()
    assert bm["workflow_type"] == "multi_step"
    assert len(bm["steps"]) >= 2
    assert bm["verification_passed"] is True
    assert "dcr_rag" in bm["engines_used"]
    assert "ml_forecast" in bm["engines_used"]

    # 6. Graceful degraded handling when dataset_id is missing for ML
    r_deg = stage6_client.post(
        "/api/v1/query",
        json={"query": "Forecast sales", "workspace_id": ws_a, "task_hint": "forecast"},
        headers=h_a,
    )
    assert r_deg.status_code == 200
    assert r_deg.json()["degraded_reasons"]

    # 7. UsageRecord attribution & cross-tenant 403 isolation
    usage = stage6_client.get(f"/api/v1/workspaces/{ws_a}/usage", headers=h_a).json()
    assert "agent_orchestration" in {r["event_type"] for r in usage["records"]}

    r_403 = stage6_client.post(
        "/api/v1/query",
        json={"query": "Forecast sales", "workspace_id": ws_a, "dataset_id": ds_id, "task_hint": "forecast"},
        headers=h_b,
    )
    assert r_403.status_code == 403


@pytest.mark.integration
def test_stage6_rag_uses_workspace_dcr_doc_ids_and_isolates_tenants(stage6_client: TestClient):
    h_a, ws_a = _setup_tenant(stage6_client, "rag-a@stage6.com", "org-rag-a")
    h_b, ws_b = _setup_tenant(stage6_client, "rag-b@stage6.com", "org-rag-b")

    # Upload a markdown document to workspace A
    up_doc = stage6_client.post(
        f"/api/v1/workspaces/{ws_a}/uploads/documents",
        files={"file": ("q1fy27.md", b"# Q1FY27 Results\nConsolidated B2C NOV grew 28% YoY and Adjusted EBITDA reached 420 crore.", "text/markdown")},
        data={"title": "Q1FY27 Results"},
        headers=h_a,
    )
    assert up_doc.status_code == 202, up_doc.text

    # Query workspace A via /api/v1/query -> returns evidence & grounded answer
    r_a = stage6_client.post(
        "/api/v1/query",
        json={"query": "What were consolidated B2C NOV and Adjusted EBITDA?", "workspace_id": ws_a, "token_budget": 200},
        headers=h_a,
    )
    assert r_a.status_code == 200, r_a.text
    body_a = r_a.json()
    assert body_a["intent"] == "rag"
    assert len(body_a["evidence"]) >= 1
    assert "[S1]" in body_a["citations"]
    assert body_a["verification_passed"] is True

    # Querying workspace A from tenant B returns 403
    r_cross = stage6_client.post(
        "/api/v1/query",
        json={"query": "What were consolidated B2C NOV?", "workspace_id": ws_a},
        headers=h_b,
    )
    assert r_cross.status_code == 403

