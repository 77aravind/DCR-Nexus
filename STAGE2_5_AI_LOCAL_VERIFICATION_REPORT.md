# Stage 2.5 — AI Local Verification Report (Step 1: Embedding & Cross-Encoder)

## 1. Configuration Correction
- Added `RERANK_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2` to `.env` and `.env.example`.
- Preserved `COLBERT_MODEL=colbert-ir/colbertv2.0` without allowing it to override `RerankSettings.model`.
- Verified `get_settings().rerank.model == "cross-encoder/ms-marco-MiniLM-L-6-v2"` and `get_settings().retrieval.embedding_model == "sentence-transformers/all-MiniLM-L6-v2"`.

## 2. Real Local Embedding Verification (`sentence-transformers/all-MiniLM-L6-v2`)
Executed with `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` (zero network downloads, zero mocks):
- **Model Loading**: Loaded from local HuggingFace cache (`~/.cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2`).
- **Embedding Dimensions**: Single query `(1, 384)`, batch `(3, 384)`.
- **L2 Normalization**: Verified `np.linalg.norm(matrix, axis=1) == 1.0` (`atol=1e-4`).
- **DenseRetriever & Cache Persistence**:
  - First `rebuild()`: `chunks_indexed=3`, `newly_embedded=3`, `reused_from_cache=0`, `embedding_dim=384`.
  - Second `rebuild()` (fresh `DenseRetriever` on same `cache_dir`): `newly_embedded=0`, `reused_from_cache=3`, identical hit order and cosine scores (`atol=1e-5`).

## 3. Real Local Cross-Encoder Verification (`cross-encoder/ms-marco-MiniLM-L-6-v2`)
Executed with `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` (zero network downloads, zero mocks):
- **Model Loading**: Loaded from local HuggingFace cache (`models--cross-encoder--ms-marco-MiniLM-L-6-v2`).
- **Reranking & Ordering**: Relevant passage ranked #1 above irrelevant high-prior-score passage (`reranking_applied=True`, `degraded_reason=None`).
- **DCR Pipeline Integration**: Verified `IngestionPipeline` (`TokenAwareChunker` + `ChromaKnowledgeStore(DeterministicHashEmbedding(32))` + `BM25Retriever` + `DenseRetriever(all-MiniLM-L6-v2)` + `HybridRetriever` + `CrossEncoderReranker(ms-marco-MiniLM-L-6-v2)`) end-to-end.

## 4. Test Results
- `.\.venv\Scripts\python.exe -m pytest tests/ai/test_local_embedding_and_reranker.py -v --tb=short`: **3 passed in 22.90s**.
- **No Groq or paid API calls were made.**

## 5. Remaining Limitations
- Live Groq LLM (`openai/gpt-oss-120b`) and DSPy optimization verification remain pending until `LLM_API_KEY` is configured in `.env` and Step 2 is approved.
