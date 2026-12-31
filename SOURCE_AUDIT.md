# Existing DCR Source — Technical Audit Notes

These notes describe the repository implementation and do not prescribe a frontend.

- `pipelines/dcr_rag.py`: main DCR RAG pipeline, including retrieval, reranking, compression, generation, token/cost/latency metadata.
- `retrieval/bm25.py`: lexical retrieval.
- `retrieval/dense.py`: Sentence Transformers dense retrieval with a local NPZ embedding cache.
- `retrieval/hybrid.py`: BM25 and dense fusion (weighted or reciprocal-rank fusion).
- `reranking/reranker.py`: Sentence Transformers Cross-Encoder reranker. This is **not ColBERT**.
- `optimization/compressor.py`: query-aware context compression.
- `optimization/dspy_optimizer.py`: DSPy optimization integration.
- `vector_store/chroma_store.py`: Chroma persistence integration.
- `vector_store/embedding_functions.py`: includes deterministic hash embeddings. In the current ingestion path, Chroma uses `DeterministicHashEmbedding(32)`; the separate `retrieval/dense.py` path performs Sentence Transformers dense retrieval. Do not assume Chroma itself is the current semantic retrieval model.
- `ingestion/`: chunking and ingestion pipeline.
- `retrieval_gateway/`: document acquisition and normalized retrieval gateway.
- `llm/`: model client abstraction and token counting.
- `evaluation/`, `storage/`, `tests/`, `scripts/`: evaluation, experiment storage, tests, and benchmarks.

The repository's Streamlit `app.py` is copied to `research/legacy_streamlit_app.py` solely to preserve existing code. It is not a frontend design for DCR Nexus.

The extraction script does not add tenant isolation, SaaS authentication, file-upload adapters, API services, or production infrastructure. Those are separate future engineering tasks and are intentionally not fabricated as part of source extraction.
