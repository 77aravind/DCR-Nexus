"""Integration tests for FastAPI endpoints using real ChromaDB/BM25 and mocked external models."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List
import sys

import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
DCR_ENGINE = ROOT / "dcr_engine"
if str(DCR_ENGINE) not in sys.path:
    sys.path.insert(0, str(DCR_ENGINE))

from config.settings import Settings  # noqa: E402
from ingestion.pipeline import IngestionPipeline  # noqa: E402
from llm.client import LLMResponse  # noqa: E402
from llm.token_counter import TokenCounter  # noqa: E402
from pipelines.dcr_rag import DCRRAGPipeline  # noqa: E402
from retrieval.dense import DenseRetriever  # noqa: E402
from reranking.reranker import CrossEncoderReranker, RerankResult, RerankedHit  # noqa: E402
from vector_store.chroma_store import ChromaKnowledgeStore  # noqa: E402
from vector_store.embedding_functions import DeterministicHashEmbedding  # noqa: E402

from backend.main import create_app  # noqa: E402
from backend.services.dcr_service import DCRService  # noqa: E402


class FakeDenseEncoder:
    """Offline deterministic encoder to avoid HuggingFace downloads during tests."""

    @property
    def name(self) -> str:
        return "fake-offline-encoder"

    def encode(self, texts: List[str]) -> np.ndarray:
        vecs = np.zeros((len(texts), 8), dtype=np.float32)
        for i, t in enumerate(texts):
            for ch in t.lower():
                vecs[i, ord(ch) % 8] += 1.0
            norm = np.linalg.norm(vecs[i])
            if norm > 0:
                vecs[i] /= norm
        return vecs


class FakeReranker(CrossEncoderReranker):
    """Deterministic offline reranker preserving CrossEncoderReranker contract."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def rerank(self, query: str, hits: List[Any], top_k: int | None = None) -> RerankResult:
        limit = top_k or len(hits)
        reranked: List[RerankedHit] = []
        for idx, h in enumerate(hits[:limit], start=1):
            reranked.append(
                RerankedHit(
                    chunk_id=h.chunk_id,
                    text=h.text,
                    metadata=h.metadata,
                    cross_encoder_score=round(1.0 / idx, 4),
                    new_rank=idx,
                    original_score=h.fused_score,
                    original_rank=h.rank,
                )
            )
        return RerankResult(
            hits=reranked,
            model="fake-cross-encoder",
            candidates_in=len(hits),
            reranking_applied=True,
            latency_ms={"scoring": 1.2},
        )


class FakeLLMClient:
    """Offline mock LLMClient returning structured LLMResponse."""

    def __init__(self, raise_exc: Exception | None = None) -> None:
        self.raise_exc = raise_exc

    def complete(self, system: str, user: str, **kwargs: Any) -> LLMResponse:
        if self.raise_exc is not None:
            raise self.raise_exc
        return LLMResponse(
            answer="Revenue grew 18% in Q4 driven by enterprise subscriptions [1].",
            prompt_tokens=120,
            completion_tokens=15,
            total_tokens=135,
            prompt_tokens_tiktoken=120,
            latency_ms=12.5,
            model="gpt-4o-mini-mock",
            cost_usd=0.00012,
            finish_reason="stop",
        )


def _build_test_client(tmp_path: Path, llm_client: Any = None) -> TestClient:
    base = Settings()
    settings = replace(
        base,
        paths=replace(
            base.paths,
            chroma_dir=tmp_path / "chroma",
        ),
        vector_store=replace(base.vector_store, persist=False),
    )

    store = ChromaKnowledgeStore(
        persist_dir=settings.paths.chroma_dir,
        collection_name=f"test_{tmp_path.name}",
        distance_metric="cosine",
        embedding_fn=DeterministicHashEmbedding(32),
        persist=False,
    )
    dense = DenseRetriever(settings=settings, encoder=FakeDenseEncoder())
    reranker = FakeReranker(settings=settings)
    ingestion_pipeline = IngestionPipeline(
        settings=settings,
        store=store,
        dense=dense,
        reranker=reranker,
    )
    token_counter = TokenCounter(settings.llm.tokenizer_encoding)
    dcr_pipeline = None
    if llm_client is not None:
        dcr_pipeline = DCRRAGPipeline(
            settings=settings,
            ingestion_pipeline=ingestion_pipeline,
            llm_client=llm_client,
            token_counter=token_counter,
        )

    service = DCRService(
        settings=settings,
        ingestion_pipeline=ingestion_pipeline,
        dcr_pipeline=dcr_pipeline,
    )
    app = create_app(dcr_service=service)
    return TestClient(app)


@pytest.mark.integration
def test_health_and_readiness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    client = _build_test_client(tmp_path)

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_ready = client.get("/health/ready")
    assert r_ready.status_code == 200
    body = r_ready.json()
    assert body["status"] == "degraded"  # LLM_API_KEY not set
    assert body["dependencies"]["vector_store"]["available"] is True
    assert body["dependencies"]["llm_provider"]["available"] is False


@pytest.mark.integration
def test_ingestion_retrieval_and_query_flow(tmp_path: Path):
    client = _build_test_client(tmp_path, llm_client=FakeLLMClient())

    # 1. Ingest documents
    ingest_res = client.post(
        "/api/v1/ingestion",
        json={
            "documents": [
                {
                    "doc_id": "doc-q4-2026",
                    "title": "Q4 Financial Summary",
                    "content": "Enterprise subscriptions drove 18% revenue growth in Q4 2026. Operating margin reached 24%.",
                    "source": "finance_report",
                    "metadata": {"quarter": "Q4", "year": 2026},
                }
            ],
            "sync_dense": True,
        },
    )
    assert ingest_res.status_code == 201
    job = ingest_res.json()
    assert job["status"] == "completed"
    assert job["chunks_produced"] >= 1
    assert job["doc_ids"] == ["doc-q4-2026"]

    # 2. Check job status endpoint
    job_res = client.get(f"/api/v1/ingestion/{job['job_id']}")
    assert job_res.status_code == 200
    assert job_res.json()["job_id"] == job["job_id"]

    # 3. Retrieval endpoint (hybrid + rerank)
    ret_res = client.post(
        "/api/v1/retrieval",
        json={"query": "Q4 revenue growth", "mode": "hybrid", "top_k": 5, "rerank": True},
    )
    assert ret_res.status_code == 200
    ret_body = ret_res.json()
    assert ret_body["total_hits"] >= 1
    assert ret_body["reranked"] is True
    assert ret_body["hits"][0]["doc_id"] == "doc-q4-2026"
    assert ret_body["hits"][0]["rerank_score"] is not None

    # 4. Query endpoint
    q_res = client.post(
        "/api/v1/query",
        json={"query": "What drove Q4 revenue growth?", "sync_ingest": False},
    )
    assert q_res.status_code == 200
    q_body = q_res.json()
    assert "18%" in q_body["answer"]
    assert q_body["citations"] == ["[1]"]
    assert len(q_body["evidence"]) == 1
    assert q_body["evidence"][0]["doc_id"] == "doc-q4-2026"
    assert q_body["evidence"][0]["source_name"] == "Q4 Financial Summary"
    assert q_body["tokens"]["input_tokens"] == 120
    assert q_body["tokens"]["output_tokens"] == 15
    assert q_body["tokens"]["total_tokens"] == 135
    assert q_body["estimated_cost_usd"] == pytest.approx(0.00012)
    assert q_body["latency"]["total_ms"] is not None


@pytest.mark.integration
def test_error_handling_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    # 1. Missing ingestion job -> 404
    client = _build_test_client(tmp_path)
    r_404 = client.get("/api/v1/ingestion/nonexistent-job")
    assert r_404.status_code == 404
    assert r_404.json()["error"]["code"] == "NOT_FOUND"

    # 2. Invalid request payload -> 422
    r_422 = client.post("/api/v1/retrieval", json={"query": ""})
    assert r_422.status_code == 422
    assert r_422.json()["error"]["code"] == "VALIDATION_ERROR"

    # 3. Missing LLM_API_KEY on /api/v1/query -> 500 CONFIGURATION_ERROR
    r_cfg = client.post("/api/v1/query", json={"query": "test"})
    assert r_cfg.status_code == 500
    assert r_cfg.json()["error"]["code"] == "CONFIGURATION_ERROR"

    # 4. Timeout during LLM call -> 504 SERVICE_TIMEOUT
    timeout_client = _build_test_client(tmp_path, llm_client=FakeLLMClient(raise_exc=TimeoutError("timed out")))
    r_504 = timeout_client.post("/api/v1/query", json={"query": "test"})
    assert r_504.status_code == 504
    assert r_504.json()["error"]["code"] == "SERVICE_TIMEOUT"
