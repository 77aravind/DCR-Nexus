"""Real local Sentence Transformers & Cross-Encoder verification (zero mocks, offline cache)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from backend.core.config import ensure_dcr_engine_on_path

ensure_dcr_engine_on_path()

from config.settings import Settings, get_settings  # noqa: E402
from ingestion.pipeline import IngestionPipeline  # noqa: E402
from reranking.reranker import CrossEncoderReranker  # noqa: E402
from retrieval.dense import DenseRetriever, SentenceTransformerEncoder  # noqa: E402
from retrieval.hybrid import HybridHit  # noqa: E402
from retrieval_gateway.models import RetrievedDocument, SourceMetadata  # noqa: E402
from vector_store.chroma_store import ChromaKnowledgeStore  # noqa: E402
from vector_store.embedding_functions import DeterministicHashEmbedding  # noqa: E402


@pytest.mark.external
def test_settings_resolves_cross_encoder_rerank_model():
    settings = get_settings()
    assert settings.retrieval.embedding_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert settings.rerank.model == "cross-encoder/ms-marco-MiniLM-L-6-v2"


@pytest.mark.external
def test_real_local_embedding_and_dense_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")

    encoder = SentenceTransformerEncoder("sentence-transformers/all-MiniLM-L6-v2")

    # Single & batch encoding
    single = encoder.encode(["Quarterly revenue grew 18%."])
    assert single.shape == (1, 384)

    texts = [
        "Quarterly revenue grew 18% driven by enterprise SaaS subscriptions.",
        "The cafeteria serves lunch between noon and two o'clock.",
        "Operating margin improved to 24% after cloud cost optimization.",
    ]
    batch = encoder.encode(texts)
    assert batch.shape == (3, 384)

    # Verify DenseRetriever indexing, L2 normalization, and disk cache persistence
    base = Settings()
    settings = replace(
        base,
        paths=replace(base.paths, cache_dir=tmp_path / "cache", chroma_dir=tmp_path / "chroma"),
        vector_store=replace(base.vector_store, persist=False),
    )

    retriever_1 = DenseRetriever(settings=settings, encoder=encoder)
    corpus = {
        "ids": ["c1", "c2", "c3"],
        "documents": texts,
        "metadatas": [
            {"doc_id": "d1", "title": "Finance"},
            {"doc_id": "d2", "title": "Facilities"},
            {"doc_id": "d3", "title": "Operations"},
        ],
    }
    rep1 = retriever_1.rebuild(corpus)
    assert rep1.chunks_indexed == 3
    assert rep1.newly_embedded == 3
    assert rep1.reused_from_cache == 0
    assert rep1.embedding_dim == 384
    assert retriever_1._matrix is not None
    norms = np.linalg.norm(retriever_1._matrix, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-4)

    hits1 = retriever_1.search("enterprise SaaS revenue growth", top_k=3)
    assert len(hits1) == 3
    assert hits1[0].chunk_id == "c1"
    assert hits1[0].score > hits1[1].score

    # Reload with fresh DenseRetriever pointing at the same cache_dir
    retriever_2 = DenseRetriever(settings=settings, encoder=encoder)
    rep2 = retriever_2.rebuild(corpus)
    assert rep2.newly_embedded == 0
    assert rep2.reused_from_cache == 3

    hits2 = retriever_2.search("enterprise SaaS revenue growth", top_k=3)
    assert [h.chunk_id for h in hits2] == [h.chunk_id for h in hits1]
    assert np.allclose([h.score for h in hits2], [h.score for h in hits1], atol=1e-5)


@pytest.mark.external
def test_real_local_cross_encoder_and_dcr_integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")

    base = Settings()
    settings = replace(
        base,
        paths=replace(base.paths, cache_dir=tmp_path / "cache", chroma_dir=tmp_path / "chroma"),
        vector_store=replace(base.vector_store, persist=False),
        rerank=replace(base.rerank, model="cross-encoder/ms-marco-MiniLM-L-6-v2", top_k=3),
    )

    reranker = CrossEncoderReranker(settings=settings)
    candidates = [
        HybridHit(
            chunk_id="irrelevant",
            text="The weather in Seattle is often rainy during November.",
            metadata={"doc_id": "d_rain"},
            fused_score=0.9,
            rank=1,
        ),
        HybridHit(
            chunk_id="relevant",
            text="PostgreSQL Row-Level Security isolates tenant rows using session settings.",
            metadata={"doc_id": "d_rls"},
            fused_score=0.4,
            rank=2,
        ),
    ]
    rr = reranker.rerank("How does PostgreSQL Row-Level Security isolate tenants?", candidates, top_k=2)
    assert rr.reranking_applied is True
    assert rr.degraded_reason is None
    assert rr.hits[0].chunk_id == "relevant"
    assert rr.hits[0].cross_encoder_score > rr.hits[1].cross_encoder_score

    # End-to-end integration with ChromaKnowledgeStore + BM25 + DenseRetriever + CrossEncoderReranker
    store = ChromaKnowledgeStore(
        persist_dir=settings.paths.chroma_dir,
        collection_name="local_ai_verify",
        distance_metric="cosine",
        embedding_fn=DeterministicHashEmbedding(32),
        persist=False,
    )
    pipeline = IngestionPipeline(
        settings=settings,
        store=store,
        dense=DenseRetriever(settings=settings),
        reranker=reranker,
    )
    docs = [
        RetrievedDocument(
            doc_id="doc-1",
            text=(
                "DCR Nexus uses Cross-Encoder reranking with ms-marco-MiniLM-L-6-v2 to reorder "
                "hybrid BM25 and dense retrieval candidates accurately before context compression."
            ),
            metadata=SourceMetadata(
                title="Architecture",
                url="dcr-nexus://docs/doc-1",
                source_type="direct_upload",
                source_name="Architecture",
            ),
        ),
        RetrievedDocument(
            doc_id="doc-2",
            text=(
                "Quarterly office supplies budget includes printer paper, notebooks, pens, desk lamps, "
                "and coffee beans for the third-floor breakroom kitchen."
            ),
            metadata=SourceMetadata(
                title="Office",
                url="dcr-nexus://docs/doc-2",
                source_type="direct_upload",
                source_name="Office",
            ),
        ),
    ]
    chunks = pipeline.chunker.chunk_documents(docs)
    pipeline.store.upsert_chunks(chunks)
    pipeline._refresh_bm25()
    pipeline.refresh_dense()

    res = pipeline.reranked_search("Which reranking method does DCR Nexus use?", candidate_k=5, final_k=2)
    assert res.reranking_applied is True
    assert len(res.hits) >= 1
    assert res.hits[0].metadata.get("doc_id") == "doc-1"
