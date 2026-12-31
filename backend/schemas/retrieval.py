"""Retrieval endpoint request and response schemas."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class RetrievalRequest(BaseModel):
    query: str = Field(..., min_length=1, description="Search query.")
    mode: Literal["hybrid", "bm25", "dense"] = Field(
        default="hybrid",
        description="Retrieval mode using existing DCR retrievers.",
    )
    top_k: Optional[int] = Field(default=None, ge=1, le=100, description="Number of candidates to retrieve.")
    rerank: bool = Field(default=False, description="Whether to apply CrossEncoderReranker to retrieved hits.")
    rerank_top_k: Optional[int] = Field(default=None, ge=1, le=50, description="Top-k after reranking.")
    doc_ids: Optional[List[str]] = Field(default=None, description="Optional document IDs to filter retrieval.")
    workspace_id: Optional[str] = Field(default=None, description="Optional workspace ID for tenant-scoped retrieval.")
    compress: bool = Field(default=False, description="Whether to apply dynamic context compression.")
    max_context_tokens: Optional[int] = Field(default=None, ge=32, le=16000)
    max_context_chars: Optional[int] = Field(default=None, ge=100, le=100000)
    compression_strategy: Literal["extractive", "sentence_prune", "budget_trim"] = "extractive"


class RetrievalHitSchema(BaseModel):
    chunk_id: str
    doc_id: Optional[str] = None
    source_name: Optional[str] = None
    text: str
    rank: int
    retrieval_score: float
    bm25_score: Optional[float] = None
    dense_score: Optional[float] = None
    rerank_score: Optional[float] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    compressed_text: Optional[str] = None
    compression_ratio: Optional[float] = None


class RetrievalResponse(BaseModel):
    query: str
    mode: str
    total_hits: int
    reranked: bool
    hits: List[RetrievalHitSchema] = Field(default_factory=list)
    latency_ms: Dict[str, float] = Field(default_factory=dict)
    warnings: List[str] = Field(default_factory=list)
    degraded_reasons: Dict[str, str] = Field(default_factory=dict)
    compressed: bool = False
    compressed_context: Optional[str] = None
    original_chars: Optional[int] = None
    compressed_chars: Optional[int] = None
    compression_ratio: Optional[float] = None

