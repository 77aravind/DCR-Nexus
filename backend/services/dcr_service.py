"""Service wrapper around the existing DCR engine modules."""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from backend.core.config import ensure_dcr_engine_on_path, load_dcr_settings
from backend.core.errors import (
    ConfigurationError,
    DocumentNotFoundError,
    EmbeddingError,
    InvalidInputError,
    LLMProviderError,
    RetrievalError,
    ServiceTimeoutError,
    VectorStoreError,
)
from backend.schemas.common import DependencyStatus
from backend.schemas.ingestion import IngestionJobResponse, IngestionRequest
from backend.schemas.query import (
    EvidenceItem,
    LatencyMetrics,
    QueryRequest,
    QueryResponse,
    TokenMetrics,
)
from backend.schemas.retrieval import RetrievalHitSchema, RetrievalRequest, RetrievalResponse

ensure_dcr_engine_on_path()

from config.settings import Settings  # noqa: E402
from ingestion.pipeline import IngestionPipeline  # noqa: E402
from llm.client import LLMClient  # noqa: E402
from llm.token_counter import TokenCounter  # noqa: E402
from pipelines.dcr_rag import DCRRAGPipeline, DCRRAGResult  # noqa: E402
from retrieval_gateway.models import RetrievedDocument, SourceMetadata, stable_hash  # noqa: E402

logger = logging.getLogger("dcr_nexus.service")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _extract_doc_id(metadata: Dict[str, Any]) -> Optional[str]:
    for key in ("doc_id", "document_id", "source_id"):
        val = metadata.get(key)
        if val is not None:
            return str(val)
    return None


def _extract_source_name(metadata: Dict[str, Any]) -> Optional[str]:
    for key in ("title", "source_name", "source", "url"):
        val = metadata.get(key)
        if val:
            return str(val)
    return None


class DCRService:
    """Coordinates DCR ingestion, retrieval, and RAG execution for the FastAPI layer."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        ingestion_pipeline: Optional[IngestionPipeline] = None,
        dcr_pipeline: Optional[DCRRAGPipeline] = None,
    ) -> None:
        self.settings = settings or load_dcr_settings()
        self._ingestion_pipeline = ingestion_pipeline
        self._dcr_pipeline = dcr_pipeline
        self._token_counter: Optional[TokenCounter] = None
        self._jobs: Dict[str, IngestionJobResponse] = {}

    @property
    def token_counter(self) -> TokenCounter:
        if self._token_counter is None:
            self._token_counter = TokenCounter(self.settings.llm.tokenizer_encoding)
        return self._token_counter

    @property
    def ingestion_pipeline(self) -> IngestionPipeline:
        if self._ingestion_pipeline is None:
            try:
                self._ingestion_pipeline = IngestionPipeline(self.settings)
            except Exception as exc:
                raise VectorStoreError(f"Failed to initialize DCR IngestionPipeline: {exc}") from exc
        return self._ingestion_pipeline

    def _get_dcr_pipeline(self) -> DCRRAGPipeline:
        if self._dcr_pipeline is None:
            try:
                llm_client = LLMClient(
                    llm_settings=self.settings.llm,
                    pricing=self.settings.pricing,
                    token_counter=self.token_counter,
                )
            except EnvironmentError as exc:
                raise ConfigurationError(str(exc)) from exc
            except Exception as exc:
                raise LLMProviderError(f"Failed to initialize LLMClient: {exc}") from exc

            self._dcr_pipeline = DCRRAGPipeline(
                settings=self.settings,
                ingestion_pipeline=self.ingestion_pipeline,
                llm_client=llm_client,
                token_counter=self.token_counter,
            )
        return self._dcr_pipeline

    # ------------------------------------------------------------------ #
    # Readiness
    # ------------------------------------------------------------------ #

    def check_readiness(self) -> Dict[str, DependencyStatus]:
        deps: Dict[str, DependencyStatus] = {}

        try:
            pipeline = self.ingestion_pipeline
            doc_count = pipeline.store.count()
            deps["vector_store"] = DependencyStatus(
                name="chromadb",
                available=True,
                detail=f"connected (chunks={doc_count})",
            )
            deps["bm25_index"] = DependencyStatus(
                name="bm25",
                available=True,
                detail=f"index_size={pipeline.bm25.index_size}",
            )
            deps["dense_index"] = DependencyStatus(
                name="dense_retriever",
                available=True,
                detail=f"index_size={pipeline.dense.index_size}",
            )
        except Exception as exc:
            deps["vector_store"] = DependencyStatus(
                name="chromadb",
                available=False,
                detail=str(exc),
            )

        has_api_key = bool(self.settings.llm.api_key)
        deps["llm_provider"] = DependencyStatus(
            name=self.settings.llm.provider,
            available=has_api_key,
            detail=(
                f"model={self.settings.llm.model}"
                if has_api_key
                else "LLM_API_KEY is not configured"
            ),
        )
        return deps

    # ------------------------------------------------------------------ #
    # Ingestion
    # ------------------------------------------------------------------ #

    def ingest(
        self,
        request: IngestionRequest,
        *,
        tenant_metadata: Optional[Dict[str, str]] = None,
    ) -> IngestionJobResponse:
        job_id = str(uuid.uuid4())
        created_at = _utc_iso()
        pipeline = self.ingestion_pipeline

        if request.query:
            mode = "gateway_query"
            try:
                res = pipeline.ingest(request.query, sync_dense=request.sync_dense)
            except Exception as exc:
                job = IngestionJobResponse(
                    job_id=job_id,
                    status="failed",
                    mode=mode,
                    query=request.query,
                    error=str(exc),
                    created_at=created_at,
                    completed_at=_utc_iso(),
                )
                self._jobs[job_id] = job
                raise RetrievalError(f"Gateway ingestion failed: {exc}") from exc

            warnings = [str(err) for err in res.gateway_result.errors] if res.gateway_result.errors else []
            status_str = "empty" if res.is_empty else "completed"
            job = IngestionJobResponse(
                job_id=job_id,
                status=status_str,
                mode=mode,
                query=request.query,
                documents_received=len(res.gateway_result.documents),
                chunks_produced=res.chunks_produced,
                bm25_index_size=res.bm25_index_size,
                dense_index_size=res.dense_index_size,
                doc_ids=list(res.current_query_doc_ids),
                latency_ms={k: round(float(v), 3) for k, v in res.latency_ms.items()},
                warnings=warnings,
                created_at=created_at,
                completed_at=_utc_iso(),
            )
            self._jobs[job_id] = job
            return job

        # Direct plain-text document ingestion
        mode = "direct_documents"
        docs = request.documents or []
        if not docs:
            raise InvalidInputError("No documents provided for ingestion.")

        timings: Dict[str, float] = {}
        retrieved_docs: List[RetrievedDocument] = []
        for doc in docs:
            doc_id = doc.doc_id or stable_hash(doc.title, doc.source, doc.content[:128])
            extra_meta = dict(doc.metadata)
            if tenant_metadata:
                extra_meta.update(tenant_metadata)
            meta = SourceMetadata(
                title=doc.title,
                url=doc.url or f"dcr-nexus://documents/{doc_id}",
                source_type=doc.source,
                source_name=doc.title,
                extra=extra_meta,
            )
            retrieved_docs.append(RetrievedDocument(doc_id=doc_id, text=doc.content, metadata=meta))

        try:
            t0 = time.perf_counter()
            chunks = pipeline.chunker.chunk_documents(retrieved_docs)
            timings["chunking"] = round((time.perf_counter() - t0) * 1000.0, 3)

            t1 = time.perf_counter()
            pipeline.store.upsert_chunks(chunks)
            timings["vector_store_upsert"] = round((time.perf_counter() - t1) * 1000.0, 3)

            t2 = time.perf_counter()
            pipeline._refresh_bm25()
            timings["bm25_rebuild"] = round((time.perf_counter() - t2) * 1000.0, 3)

            dense_size = pipeline.dense.index_size
            if request.sync_dense:
                t3 = time.perf_counter()
                try:
                    pipeline.refresh_dense()
                except Exception as exc:
                    raise EmbeddingError(f"Dense index rebuild failed: {exc}") from exc
                timings["dense_rebuild"] = round((time.perf_counter() - t3) * 1000.0, 3)
                dense_size = pipeline.dense.index_size

            doc_ids = [d.doc_id for d in retrieved_docs]
            pipeline.last_ingested_doc_ids = doc_ids
        except EmbeddingError:
            raise
        except Exception as exc:
            job = IngestionJobResponse(
                job_id=job_id,
                status="failed",
                mode=mode,
                documents_received=len(docs),
                error=str(exc),
                created_at=created_at,
                completed_at=_utc_iso(),
            )
            self._jobs[job_id] = job
            raise VectorStoreError(f"Document ingestion failed: {exc}") from exc

        job = IngestionJobResponse(
            job_id=job_id,
            status="completed",
            mode=mode,
            documents_received=len(retrieved_docs),
            chunks_produced=len(chunks),
            bm25_index_size=pipeline.bm25.index_size,
            dense_index_size=dense_size,
            doc_ids=doc_ids,
            latency_ms=timings,
            created_at=created_at,
            completed_at=_utc_iso(),
        )
        self._jobs[job_id] = job
        return job

    def get_ingestion_job(self, job_id: str) -> IngestionJobResponse:
        job = self._jobs.get(job_id)
        if job is None:
            raise DocumentNotFoundError(f"Ingestion job '{job_id}' was not found.")
        return job

    # ------------------------------------------------------------------ #
    # Retrieval
    # ------------------------------------------------------------------ #

    def retrieve(
        self,
        request: RetrievalRequest,
        *,
        allowed_doc_ids_override: Optional[List[str]] = None,
    ) -> RetrievalResponse:
        pipeline = self.ingestion_pipeline
        top_k = request.top_k or self.settings.retrieval.hybrid_top_k
        latencies: Dict[str, float] = {}
        warnings: List[str] = []
        degraded: Dict[str, str] = {}

        effective_doc_ids = (
            allowed_doc_ids_override if allowed_doc_ids_override is not None else request.doc_ids
        )
        if effective_doc_ids is not None and len(effective_doc_ids) == 0:
            return RetrievalResponse(
                query=request.query,
                mode=request.mode,
                total_hits=0,
                reranked=False,
                hits=[],
                latency_ms={"retrieval_ms": 0.0},
                warnings=["No authorized documents available in this workspace."],
                degraded_reasons={},
            )

        t0 = time.perf_counter()
        raw_hits: List[RetrievalHitSchema] = []
        try:
            if request.mode == "bm25":
                bm25_hits = pipeline.bm25.search(request.query, top_k=top_k, allowed_doc_ids=effective_doc_ids)
                for idx, h in enumerate(bm25_hits, start=1):
                    meta = dict(h.metadata)
                    raw_hits.append(
                        RetrievalHitSchema(
                            chunk_id=h.chunk_id,
                            doc_id=_extract_doc_id(meta),
                            source_name=_extract_source_name(meta),
                            text=h.text,
                            rank=idx,
                            retrieval_score=float(h.score),
                            bm25_score=float(h.score),
                            metadata=meta,
                        )
                    )
            elif request.mode == "dense":
                dense_hits = pipeline.dense.search(request.query, top_k=top_k, allowed_doc_ids=effective_doc_ids)
                for idx, h in enumerate(dense_hits, start=1):
                    meta = dict(h.metadata)
                    raw_hits.append(
                        RetrievalHitSchema(
                            chunk_id=h.chunk_id,
                            doc_id=_extract_doc_id(meta),
                            source_name=_extract_source_name(meta),
                            text=h.text,
                            rank=idx,
                            retrieval_score=float(h.score),
                            dense_score=float(h.score),
                            metadata=meta,
                        )
                    )
            else:
                hybrid_res = pipeline.hybrid.search(request.query, top_k=top_k, allowed_doc_ids=effective_doc_ids)
                warnings.extend(hybrid_res.warnings)
                for h in hybrid_res.hits:
                    meta = dict(h.metadata)
                    raw_hits.append(
                        RetrievalHitSchema(
                            chunk_id=h.chunk_id,
                            doc_id=_extract_doc_id(meta),
                            source_name=_extract_source_name(meta),
                            text=h.text,
                            rank=h.rank,
                            retrieval_score=float(h.fused_score),
                            bm25_score=float(h.bm25_score) if h.bm25_score is not None else None,
                            dense_score=float(h.dense_score) if h.dense_score is not None else None,
                            metadata=meta,
                        )
                    )
        except Exception as exc:
            raise RetrievalError(f"Retrieval failed in '{request.mode}' mode: {exc}") from exc

        latencies["retrieval_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        reranked_applied = False
        if request.rerank and raw_hits:
            from retrieval.hybrid import HybridHit

            candidates = [
                HybridHit(
                    chunk_id=h.chunk_id,
                    text=h.text,
                    metadata=h.metadata,
                    fused_score=h.retrieval_score,
                    rank=h.rank,
                    bm25_score=h.bm25_score,
                    dense_score=h.dense_score,
                )
                for h in raw_hits
            ]
            t1 = time.perf_counter()
            rerank_res = pipeline.reranker.rerank(
                request.query,
                candidates,
                top_k=request.rerank_top_k or self.settings.rerank.top_k,
            )
            latencies["reranking_ms"] = round((time.perf_counter() - t1) * 1000.0, 3)
            reranked_applied = rerank_res.reranking_applied
            if not rerank_res.reranking_applied and rerank_res.degraded_reason:
                degraded["reranking"] = rerank_res.degraded_reason

            by_chunk_id = {h.chunk_id: h for h in raw_hits}
            raw_hits = [
                RetrievalHitSchema(
                    chunk_id=rh.chunk_id,
                    doc_id=_extract_doc_id(dict(rh.metadata)),
                    source_name=_extract_source_name(dict(rh.metadata)),
                    text=rh.text,
                    rank=rh.new_rank,
                    retrieval_score=float(rh.original_score) if rh.original_score is not None else 0.0,
                    bm25_score=by_chunk_id[rh.chunk_id].bm25_score if rh.chunk_id in by_chunk_id else None,
                    dense_score=by_chunk_id[rh.chunk_id].dense_score if rh.chunk_id in by_chunk_id else None,
                    rerank_score=float(rh.cross_encoder_score) if rh.cross_encoder_score is not None else None,
                    metadata=dict(rh.metadata),
                )
                for rh in rerank_res.hits
            ]

        compressed_flag = False
        compressed_context: Optional[str] = None
        original_chars: Optional[int] = None
        compressed_chars: Optional[int] = None
        compression_ratio: Optional[float] = None

        if request.compress:
            from backend.services.context_compression import compress_hits

            t2 = time.perf_counter()
            comp_res = compress_hits(
                request.query,
                raw_hits,
                strategy=request.compression_strategy,
                max_context_tokens=request.max_context_tokens,
                max_context_chars=request.max_context_chars,
            )
            latencies["compression_ms"] = round((time.perf_counter() - t2) * 1000.0, 3)
            compressed_flag = True
            compressed_context = comp_res.compressed_context
            original_chars = comp_res.original_chars
            compressed_chars = comp_res.compressed_chars
            compression_ratio = comp_res.compression_ratio
            for hit, per_hit in zip(raw_hits, comp_res.per_hit):
                hit.compressed_text = per_hit.compressed_text
                hit.compression_ratio = per_hit.compression_ratio

        return RetrievalResponse(
            query=request.query,
            mode=request.mode,
            total_hits=len(raw_hits),
            reranked=reranked_applied,
            hits=raw_hits,
            latency_ms=latencies,
            warnings=warnings,
            degraded_reasons=degraded,
            compressed=compressed_flag,
            compressed_context=compressed_context,
            original_chars=original_chars,
            compressed_chars=compressed_chars,
            compression_ratio=compression_ratio,
        )

    # ------------------------------------------------------------------ #
    # End-to-End DCR Query
    # ------------------------------------------------------------------ #

    def query(
        self,
        request: QueryRequest,
        *,
        allowed_doc_ids_override: Optional[List[str]] = None,
    ) -> QueryResponse:
        pipeline = self._get_dcr_pipeline()
        if allowed_doc_ids_override is not None and pipeline.ingestion_pipeline is not None:
            pipeline.ingestion_pipeline.last_ingested_doc_ids = list(allowed_doc_ids_override)
        try:
            result: DCRRAGResult = pipeline.run(
                query=request.query,
                candidate_k=request.candidate_k,
                rerank_top_k=request.rerank_top_k,
                token_budget=request.token_budget,
                sync_ingest=request.sync_ingest,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
            )
        except TimeoutError as exc:
            raise ServiceTimeoutError(f"DCR pipeline timed out: {exc}") from exc
        except ConfigurationError:
            raise
        except EnvironmentError as exc:
            raise ConfigurationError(str(exc)) from exc
        except Exception as exc:
            msg = str(exc)
            if "api_key" in msg.lower() or "openai" in msg.lower() or "llm" in msg.lower():
                raise LLMProviderError(f"LLM generation failed: {msg}") from exc
            raise RetrievalError(f"DCR pipeline execution failed: {msg}") from exc

        evidence: List[EvidenceItem] = []
        citations: List[str] = []

        if result.reranked_hits:
            for idx, hit in enumerate(result.reranked_hits, start=1):
                meta = dict(hit.metadata)
                cit_id = f"[{idx}]"
                citations.append(cit_id)
                evidence.append(
                    EvidenceItem(
                        citation_id=cit_id,
                        doc_id=_extract_doc_id(meta),
                        source_name=_extract_source_name(meta),
                        chunk_id=hit.chunk_id,
                        text=hit.text,
                        retrieval_score=float(hit.original_score) if hit.original_score is not None else None,
                        rerank_score=float(hit.cross_encoder_score) if hit.cross_encoder_score is not None else None,
                        metadata=meta,
                    )
                )
        elif result.hybrid_hits:
            for idx, hit in enumerate(result.hybrid_hits, start=1):
                meta = dict(hit.metadata)
                cit_id = f"[{idx}]"
                citations.append(cit_id)
                evidence.append(
                    EvidenceItem(
                        citation_id=cit_id,
                        doc_id=_extract_doc_id(meta),
                        source_name=_extract_source_name(meta),
                        chunk_id=hit.chunk_id,
                        text=hit.text,
                        retrieval_score=float(hit.fused_score),
                        rerank_score=None,
                        metadata=meta,
                    )
                )

        lat = result.latency_ms or {}
        latency = LatencyMetrics(
            ingest_ms=lat.get("ingest"),
            retrieval_ms=lat.get("hybrid_search"),
            reranking_ms=lat.get("reranking"),
            dspy_optimization_ms=lat.get("dspy_optimization"),
            compression_ms=lat.get("compression"),
            generation_ms=lat.get("generation"),
            total_ms=lat.get("total"),
        )

        tokens = TokenMetrics(
            input_tokens=result.prompt_tokens,
            output_tokens=result.completion_tokens,
            total_tokens=result.total_tokens,
            raw_context_tokens=result.raw_context_tokens,
            dspy_context_tokens=result.dspy_context_tokens,
            compressed_context_tokens=result.final_context_tokens,
            context_reduction_tokens=result.token_reduction_tokens,
            context_reduction_ratio=result.token_reduction_ratio,
            tokens_estimated=self.token_counter.is_estimated,
        )

        return QueryResponse(
            query=result.query,
            answer=result.answer,
            model=result.model,
            provider=self.settings.llm.provider,
            finish_reason=result.finish_reason,
            evidence=evidence,
            citations=citations,
            latency=latency,
            tokens=tokens,
            estimated_cost_usd=result.cost_usd,
            warnings=list(result.warnings),
            degraded_reasons=dict(result.degraded_reasons),
        )

