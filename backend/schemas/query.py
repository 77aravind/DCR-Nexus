"""DCR Query endpoint request and response schemas."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=1, description="User question to answer via the DCR pipeline.")
    candidate_k: Optional[int] = Field(default=None, ge=1, le=100, description="Hybrid retrieval pool size.")
    rerank_top_k: Optional[int] = Field(default=None, ge=1, le=50, description="Cross-encoder top-k limit.")
    token_budget: Optional[int] = Field(default=None, ge=50, le=32000, description="Compression token budget.")
    sync_ingest: bool = Field(
        default=False,
        description="If True, runs RetrievalGateway ingestion for this query before retrieval.",
    )
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=8192)
    workspace_id: Optional[str] = None
    dataset_id: Optional[str] = None
    doc_ids: Optional[List[str]] = None
    task_hint: Optional[str] = None
    enable_multi_step: bool = True


class EvidenceItem(BaseModel):
    citation_id: str
    doc_id: Optional[str] = None
    source_name: Optional[str] = None
    chunk_id: Optional[str] = None
    text: str
    retrieval_score: Optional[float] = None
    rerank_score: Optional[float] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class LatencyMetrics(BaseModel):
    ingest_ms: Optional[float] = None
    retrieval_ms: Optional[float] = None
    reranking_ms: Optional[float] = None
    dspy_optimization_ms: Optional[float] = None
    compression_ms: Optional[float] = None
    generation_ms: Optional[float] = None
    total_ms: Optional[float] = None


class TokenMetrics(BaseModel):
    input_tokens: int
    output_tokens: int
    total_tokens: int
    raw_context_tokens: int
    dspy_context_tokens: int
    compressed_context_tokens: int
    context_reduction_tokens: int
    context_reduction_ratio: Optional[float] = None
    tokens_estimated: bool = Field(
        default=False,
        description="True if tiktoken was unavailable and approximate token counting was used.",
    )


class QueryResponse(BaseModel):
    query: str
    answer: str
    model: str
    provider: str
    finish_reason: str
    evidence: List[EvidenceItem] = Field(default_factory=list)
    citations: List[str] = Field(default_factory=list)
    latency: LatencyMetrics
    tokens: TokenMetrics
    estimated_cost_usd: Optional[float] = None
    warnings: List[str] = Field(default_factory=list)
    degraded_reasons: Dict[str, str] = Field(default_factory=dict)
    intent: Optional[str] = None
    workflow_type: Optional[str] = None
    engine_used: Optional[str] = None
    engines_used: List[str] = Field(default_factory=list)
    model_source: Optional[str] = None
    routing_reason: Optional[str] = None
    steps: List[Dict[str, Any]] = Field(default_factory=list)
    structured_result: Optional[Dict[str, Any]] = None
    verification_passed: Optional[bool] = None

