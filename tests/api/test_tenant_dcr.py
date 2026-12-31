"""Multi-tenant DCR isolation, audit log, and usage tracking tests."""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Generator, List

import numpy as np
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.core.config import ensure_dcr_engine_on_path
from backend.db.seed import seed_rbac
from backend.db.session import create_db_engine, create_session_factory, get_db
from backend.main import create_app
from backend.services.dcr_service import DCRService
from backend.services.tenant_dcr_registry import TenantDCRRegistry

ensure_dcr_engine_on_path()

from config.settings import Settings  # noqa: E402
from ingestion.pipeline import IngestionPipeline  # noqa: E402
from llm.client import LLMResponse  # noqa: E402
from llm.token_counter import TokenCounter  # noqa: E402
from pipelines.dcr_rag import DCRRAGPipeline  # noqa: E402
from reranking.reranker import CrossEncoderReranker, RerankResult, RerankedHit  # noqa: E402
from retrieval.dense import DenseRetriever  # noqa: E402
from vector_store.chroma_store import ChromaKnowledgeStore  # noqa: E402
from vector_store.embedding_functions import DeterministicHashEmbedding  # noqa: E402


class _OfflineEncoder:
    @property
    def name(self) -> str:
        return "offline-test-encoder"

    def encode(self, texts: List[str]) -> np.ndarray:
        vecs = np.zeros((len(texts), 8), dtype=np.float32)
        for i, t in enumerate(texts):
            for ch in t.lower():
                vecs[i, ord(ch) % 8] += 1.0
            norm = np.linalg.norm(vecs[i])
            if norm > 0:
                vecs[i] /= norm
        return vecs


class _OfflineReranker(CrossEncoderReranker):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.seen_texts: List[str] = []

    def rerank(self, query: str, hits: List[Any], top_k: int | None = None) -> RerankResult:
        self.seen_texts.extend(h.text for h in hits)
        limit = top_k or len(hits)
        reranked = [
            RerankedHit(
                chunk_id=h.chunk_id,
                text=h.text,
                metadata=h.metadata,
                cross_encoder_score=round(1.0 / idx, 4),
                new_rank=idx,
                original_score=h.fused_score,
                original_rank=h.rank,
            )
            for idx, h in enumerate(hits[:limit], start=1)
        ]
        return RerankResult(
            hits=reranked,
            model="offline-cross-encoder",
            candidates_in=len(hits),
            reranking_applied=True,
            latency_ms={"scoring": 1.0},
        )


class _RecordingLLMClient:
    def __init__(self) -> None:
        self.prompts_seen: List[str] = []

    def complete(self, system: str, user: str, **kwargs: Any) -> LLMResponse:
        self.prompts_seen.append(user)
        return LLMResponse(
            answer="Mocked answer based strictly on workspace context.",
            prompt_tokens=80,
            completion_tokens=12,
            total_tokens=92,
            prompt_tokens_tiktoken=80,
            latency_ms=10.0,
            model="mock-llm",
            cost_usd=0.00009,
            finish_reason="stop",
        )


@pytest.fixture()
def multi_tenant_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "multi_tenant_dcr.sqlite3"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-unit-tests-only")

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
        paths=replace(
            base.paths,
            chroma_dir=tmp_path / "chroma",
            cache_dir=tmp_path / "cache",
        ),
        vector_store=replace(base.vector_store, persist=False),
    )

    rerankers: dict[tuple[uuid.UUID, uuid.UUID], _OfflineReranker] = {}
    llms: dict[tuple[uuid.UUID, uuid.UUID], _RecordingLLMClient] = {}

    def build_service(org_id: uuid.UUID, ws_id: uuid.UUID, tenant_settings: Settings) -> DCRService:
        store = ChromaKnowledgeStore(
            persist_dir=tenant_settings.paths.chroma_dir,
            collection_name=tenant_settings.vector_store.collection_name,
            distance_metric="cosine",
            embedding_fn=DeterministicHashEmbedding(32),
            persist=False,
        )
        dense = DenseRetriever(settings=tenant_settings, encoder=_OfflineEncoder())
        reranker = _OfflineReranker(tenant_settings)
        rerankers[(org_id, ws_id)] = reranker
        ingestion_pipeline = IngestionPipeline(
            settings=tenant_settings,
            store=store,
            dense=dense,
            reranker=reranker,
        )
        llm = _RecordingLLMClient()
        llms[(org_id, ws_id)] = llm
        dcr_pipeline = DCRRAGPipeline(
            settings=tenant_settings,
            ingestion_pipeline=ingestion_pipeline,
            llm_client=llm,
            token_counter=TokenCounter(tenant_settings.llm.tokenizer_encoding),
        )
        return DCRService(
            settings=tenant_settings,
            ingestion_pipeline=ingestion_pipeline,
            dcr_pipeline=dcr_pipeline,
        )

    registry = TenantDCRRegistry(base_settings=base_settings, service_factory=build_service)
    app = create_app(tenant_dcr_registry=registry)
    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client, registry, rerankers, llms

    engine.dispose()


def _create_tenant(client: TestClient, email: str, org_slug: str) -> tuple[dict, str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": org_slug},
    ).json()
    headers = {"Authorization": f"Bearer {reg['access_token']}"}
    org = client.post(
        "/api/v1/organizations",
        json={"name": org_slug, "slug": org_slug},
        headers=headers,
    ).json()
    ws = client.post(
        f"/api/v1/organizations/{org['id']}/workspaces",
        json={"name": "Primary", "slug": "primary"},
        headers=headers,
    ).json()
    return headers, org["id"], ws["id"]


@pytest.mark.integration
def test_cross_tenant_dcr_isolation_audit_and_usage(multi_tenant_env):
    client, registry, rerankers, llms = multi_tenant_env
    h_a, org_a_id, ws_a_id = _create_tenant(client, "alice@orga.com", "org-a")
    h_b, org_b_id, ws_b_id = _create_tenant(client, "bob@orgb.com", "org-b")

    # 1. Org A ingests confidential Project Orion data
    ing_a = client.post(
        f"/api/v1/workspaces/{ws_a_id}/ingestion",
        json={
            "documents": [
                {
                    "doc_id": "orion-secret-1",
                    "title": "Project Orion Secret Budget",
                    "content": "Project Orion has a confidential acquisition budget of 99 million dollars.",
                }
            ],
            "sync_dense": True,
        },
        headers=h_a,
    )
    assert ing_a.status_code == 201

    # 2. Org B ingests unrelated brochure
    ing_b = client.post(
        f"/api/v1/workspaces/{ws_b_id}/ingestion",
        json={
            "documents": [
                {
                    "doc_id": "brochure-1",
                    "title": "Public Brochure",
                    "content": "Our company builds cloud analytics dashboards for retail stores.",
                }
            ],
            "sync_dense": True,
        },
        headers=h_b,
    )
    assert ing_b.status_code == 201

    # Verify isolated collection & cache paths
    svc_a = registry.get_service(uuid.UUID(org_a_id), uuid.UUID(ws_a_id))
    svc_b = registry.get_service(uuid.UUID(org_b_id), uuid.UUID(ws_b_id))
    assert svc_a.settings.vector_store.collection_name != svc_b.settings.vector_store.collection_name
    assert svc_a.settings.paths.cache_dir != svc_b.settings.paths.cache_dir

    # 3. Org B queries for "Project Orion" -> must NEVER see Org A's chunks
    ret_b = client.post(
        f"/api/v1/workspaces/{ws_b_id}/retrieval",
        json={"query": "Project Orion confidential budget", "mode": "hybrid", "doc_ids": ["orion-secret-1"]},
        headers=h_b,
    )
    assert ret_b.status_code == 200
    assert ret_b.json()["total_hits"] == 0

    q_b = client.post(
        f"/api/v1/workspaces/{ws_b_id}/query",
        json={"query": "What is the Project Orion confidential budget?", "sync_ingest": False},
        headers=h_b,
    )
    assert q_b.status_code == 200
    for ev in q_b.json()["evidence"]:
        assert "orion" not in ev["text"].lower()

    # Verify Org B's reranker and LLM prompt never received Org A's text
    b_key = (uuid.UUID(org_b_id), uuid.UUID(ws_b_id))
    assert all("99 million" not in t for t in rerankers[b_key].seen_texts)
    assert all("99 million" not in p for p in llms[b_key].prompts_seen)

    # 4. Org A queries its own workspace -> retrieves Project Orion
    q_a = client.post(
        f"/api/v1/workspaces/{ws_a_id}/query",
        json={"query": "What is the Project Orion budget?", "sync_ingest": False},
        headers=h_a,
    )
    assert q_a.status_code == 200
    assert len(q_a.json()["evidence"]) >= 1
    assert "99 million" in q_a.json()["evidence"][0]["text"]

    # 5. Cross-tenant query attempt on Workspace A by Org B -> 403
    assert (
        client.post(
            f"/api/v1/workspaces/{ws_a_id}/query",
            json={"query": "steal data", "sync_ingest": False},
            headers=h_b,
        ).status_code
        == 403
    )

    # 6. Audit logs & Usage tracking attribution + isolation
    aud_a = client.get(f"/api/v1/organizations/{org_a_id}/audit-logs", headers=h_a)
    assert aud_a.status_code == 200
    actions = [item["action"] for item in aud_a.json()]
    assert "dcr.ingest" in actions
    assert "dcr.query" in actions
    assert any(item["outcome"] == "denied" for item in aud_a.json())

    # Org B cannot read Org A's audit logs or usage
    assert client.get(f"/api/v1/organizations/{org_a_id}/audit-logs", headers=h_b).status_code == 403
    assert client.get(f"/api/v1/organizations/{org_a_id}/usage", headers=h_b).status_code == 403

    usage_a = client.get(f"/api/v1/workspaces/{ws_a_id}/usage", headers=h_a)
    assert usage_a.status_code == 200
    assert usage_a.json()["total_tokens"] == 92
    assert usage_a.json()["total_estimated_cost_usd"] == pytest.approx(0.00009)
