"""Ingestion request and job status schemas."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class DocumentInput(BaseModel):
    """Direct text document input for Stage 1 ingestion."""

    doc_id: Optional[str] = Field(default=None, description="Optional caller-supplied document identifier.")
    title: str = Field(..., min_length=1, max_length=500, description="Document title or name.")
    content: str = Field(..., min_length=1, description="Plain-text content to chunk and index.")
    source: str = Field(default="direct_upload", description="Origin source identifier.")
    url: Optional[str] = Field(default=None, description="Optional source URL.")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Optional source metadata.")


class IngestionRequest(BaseModel):
    """Accepts either a gateway query or explicit text documents."""

    query: Optional[str] = Field(
        default=None,
        min_length=1,
        description="Query string passed to the existing DCR RetrievalGateway.",
    )
    documents: Optional[List[DocumentInput]] = Field(
        default=None,
        min_length=1,
        description="Direct plain-text documents to chunk and index into ChromaDB, BM25, and Dense.",
    )
    sync_dense: bool = Field(
        default=True,
        description="Whether to rebuild the DenseRetriever index immediately after ingestion.",
    )

    @model_validator(mode="after")
    def _validate_input_source(self) -> "IngestionRequest":
        if not self.query and not self.documents:
            raise ValueError("Provide either 'query' (for gateway ingestion) or 'documents' (for direct text ingestion).")
        return self


class IngestionJobResponse(BaseModel):
    job_id: str
    status: str = Field(..., description="'completed', 'empty', or 'failed'.")
    mode: str = Field(..., description="'gateway_query' or 'direct_documents'.")
    query: Optional[str] = None
    documents_received: int = 0
    chunks_produced: int = 0
    bm25_index_size: int = 0
    dense_index_size: int = 0
    doc_ids: List[str] = Field(default_factory=list)
    latency_ms: Dict[str, float] = Field(default_factory=dict)
    warnings: List[str] = Field(default_factory=list)
    error: Optional[str] = None
    created_at: str
    completed_at: Optional[str] = None

