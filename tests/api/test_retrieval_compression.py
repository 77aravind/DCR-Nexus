"""Tests for dynamic context compression & reranking in DCRService and /api/v1/retrieval."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.dependencies import get_dcr_service
from backend.api.routes.retrieval import router as retrieval_router
from backend.schemas.retrieval import RetrievalHitSchema, RetrievalRequest
from backend.services.context_compression import compress_hits
from backend.services.dcr_service import DCRService


@dataclass
class _FakeHit:
    chunk_id: str
    text: str
    metadata: Dict[str, Any]
    fused_score: float
    rank: int
    bm25_score: Optional[float] = None
    dense_score: Optional[float] = None


@dataclass
class _FakeHybridResult:
    hits: List[_FakeHit]
    warnings: List[str]


@dataclass
class _FakeRerankHit:
    chunk_id: str
    text: str
    metadata: Dict[str, Any]
    new_rank: int
    original_score: float
    cross_encoder_score: float


@dataclass
class _FakeRerankResult:
    hits: List[_FakeRerankHit]
    reranking_applied: bool = True
    degraded_reason: Optional[str] = None


class _FakeHybrid:
    def __init__(self, hits: List[_FakeHit]) -> None:
        self._hits = hits

    def search(self, query: str, *, top_k: int, allowed_doc_ids: Optional[List[str]] = None) -> _FakeHybridResult:
        filtered = self._hits
        if allowed_doc_ids is not None:
            allowed = set(allowed_doc_ids)
            filtered = [h for h in filtered if h.metadata.get("doc_id") in allowed]
        return _FakeHybridResult(hits=filtered[:top_k], warnings=[])


class _FakeReranker:
    def rerank(self, query: str, candidates: List[Any], *, top_k: int) -> _FakeRerankResult:
        reranked = [
            _FakeRerankHit(
                chunk_id=c.chunk_id,
                text=c.text,
                metadata=c.metadata,
                new_rank=idx,
                original_score=c.fused_score,
                cross_encoder_score=round(1.0 - idx * 0.1, 3),
            )
            for idx, c in enumerate(candidates[:top_k], start=1)
        ]
        return _FakeRerankResult(hits=reranked, reranking_applied=True)


class _FakePipeline:
    def __init__(self, hits: List[_FakeHit]) -> None:
        self.hybrid = _FakeHybrid(hits)
        self.reranker = _FakeReranker()


def _make_sample_hits() -> List[RetrievalHitSchema]:
    return [
        RetrievalHitSchema(
            chunk_id="c1",
            doc_id="doc-1",
            source_name="q4_report.pdf",
            text=(
                "Quarterly revenue grew 18 percent year over year due to enterprise expansion. "
                "The office cafeteria added two new espresso machines in November. "
                "Net dollar retention reached 124 percent across mid-market accounts."
            ),
            rank=1,
            retrieval_score=0.92,
        ),
        RetrievalHitSchema(
            chunk_id="c2",
            doc_id="doc-2",
            source_name="ops_notes.md",
            text=(
                "Server uptime remained at 99.98 percent throughout the quarter. "
                "Revenue forecasting accuracy improved after deploying dynamic context compression. "
                "Team offsites were scheduled for Friday afternoons."
            ),
            rank=2,
            retrieval_score=0.78,
        ),
    ]


def test_compress_hits_strategies_and_budgets():
    hits = _make_sample_hits()
    for strategy in ("extractive", "sentence_prune", "budget_trim"):
        res = compress_hits(
            "quarterly revenue retention",
            hits,
            strategy=strategy,  # type: ignore[arg-type]
            max_context_chars=180,
        )
        assert res.compressed_chars <= 180
        assert res.compressed_chars < res.original_chars
        assert 0.0 < res.compression_ratio < 1.0
        assert len(res.per_hit) == 2

    tok_res = compress_hits(
        "quarterly revenue",
        hits,
        strategy="extractive",
        max_context_tokens=40,
    )
    assert tok_res.compressed_chars <= 160
    assert tok_res.compressed_context


def test_retrieval_endpoint_compression_and_backward_compatibility():
    fake_hits = [
        _FakeHit(
            chunk_id=h.chunk_id,
            text=h.text,
            metadata={"doc_id": h.doc_id, "source_name": h.source_name},
            fused_score=h.retrieval_score,
            rank=h.rank,
        )
        for h in _make_sample_hits()
    ]
    service = DCRService.__new__(DCRService)
    service._ingestion_pipeline = _FakePipeline(fake_hits)  # type: ignore[assignment]
    from types import SimpleNamespace

    service.settings = SimpleNamespace(
        retrieval=SimpleNamespace(hybrid_top_k=10),
        rerank=SimpleNamespace(top_k=5),
    )

    app = FastAPI()
    app.include_router(retrieval_router)
    app.dependency_overrides[get_dcr_service] = lambda: service
    client = TestClient(app)

    # 1. compress=False preserves existing response shape
    r_plain = client.post(
        "/api/v1/retrieval",
        json={"query": "quarterly revenue", "mode": "hybrid", "rerank": True, "compress": False},
    )
    assert r_plain.status_code == 200
    b_plain = r_plain.json()
    assert b_plain["reranked"] is True
    assert b_plain["compressed"] is False
    assert b_plain["compressed_context"] is None
    assert "compression_ms" not in b_plain["latency_ms"]

    # 2. compress=True with rerank=True compresses within budget
    r_comp = client.post(
        "/api/v1/retrieval",
        json={
            "query": "quarterly revenue retention",
            "mode": "hybrid",
            "rerank": True,
            "compress": True,
            "max_context_chars": 200,
            "compression_strategy": "extractive",
        },
    )
    assert r_comp.status_code == 200
    b_comp = r_comp.json()
    assert b_comp["reranked"] is True
    assert b_comp["compressed"] is True
    assert b_comp["compressed_chars"] <= 200
    assert b_comp["compressed_chars"] < b_comp["original_chars"]
    assert 0.0 < b_comp["compression_ratio"] < 1.0
    assert "compression_ms" in b_comp["latency_ms"]
    assert b_comp["hits"][0]["compressed_text"] is not None

    # 3. allowed_doc_ids_override filtering remains intact
    filtered_resp = service.retrieve(
        RetrievalRequest(query="revenue", mode="hybrid", compress=True, max_context_chars=200),
        allowed_doc_ids_override=["doc-1"],
    )
    assert filtered_resp.total_hits == 1
    assert filtered_resp.hits[0].doc_id == "doc-1"


def test_retrieval_endpoint_with_workspace_id_and_compression(tmp_path, monkeypatch):
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from backend.db.seed import seed_rbac
    from backend.db.session import create_db_engine, create_session_factory, get_db
    from backend.main import create_app
    from backend.workers.celery_app import celery_app

    db_path = Path(tmp_path) / "ret_ws.sqlite3"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-unit-tests-only")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(Path(tmp_path) / "obj_store"))
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    celery_app.conf.task_always_eager = True

    command.upgrade(Config("alembic.ini"), "head")
    engine = create_db_engine(db_url)
    factory = create_session_factory(engine)
    with factory() as db:
        seed_rbac(db)
        db.commit()

    def override_get_db():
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
            json={"email": "ret-a@test.com", "password": "StrongPassword123!", "full_name": "Ret A"},
        ).json()
        h_a = {"Authorization": f"Bearer {reg_a['access_token']}"}
        org_a = client.post("/api/v1/organizations", json={"name": "Eternal", "slug": "eternal-ret"}, headers=h_a).json()
        ws_a = client.post(
            f"/api/v1/organizations/{org_a['id']}/workspaces",
            json={"name": "Zomato", "slug": "zomato-ret"},
            headers=h_a,
        ).json()["id"]

        reg_b = client.post(
            "/api/v1/auth/register",
            json={"email": "ret-b@test.com", "password": "StrongPassword123!", "full_name": "Ret B"},
        ).json()
        h_b = {"Authorization": f"Bearer {reg_b['access_token']}"}

        up = client.post(
            f"/api/v1/workspaces/{ws_a}/uploads/documents",
            files={
                "file": (
                    "q1fy27.md",
                    b"# Q1FY27 Results\nConsolidated B2C NOV grew 28% YoY. Adjusted Revenue reached 4,200 crore and Adjusted EBITDA was 420 crore in Q1FY27.",
                    "text/markdown",
                )
            },
            data={"title": "Q1FY27 Results"},
            headers=h_a,
        )
        assert up.status_code == 202, up.text

        res = client.post(
            "/api/v1/retrieval",
            json={
                "query": "What were consolidated B2C NOV, Adjusted Revenue, and Adjusted EBITDA in Q1FY27",
                "workspace_id": ws_a,
                "mode": "hybrid",
                "rerank": True,
                "compress": True,
                "compression_strategy": "extractive",
                "max_context_tokens": 250,
            },
            headers=h_a,
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total_hits"] >= 1
        assert body["compressed"] is True
        assert body["original_chars"] > 0
        assert body["compressed_chars"] > 0
        assert 0.0 < body["compression_ratio"] <= 1.0
        assert body["compressed_context"]
        assert body["hits"][0]["compressed_text"]

        # Cross-tenant isolation -> 403
        res_403 = client.post(
            "/api/v1/retrieval",
            json={"query": "B2C NOV", "workspace_id": ws_a, "compress": True},
            headers=h_b,
        )
        assert res_403.status_code == 403
    engine.dispose()
