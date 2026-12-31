"""Unit tests for Pydantic schemas, error handlers, and secret-safe logging."""

from __future__ import annotations

import logging

import pytest
from pydantic import ValidationError

from backend.core.logging import SecretRedactionFilter
from backend.schemas.ingestion import IngestionRequest
from backend.schemas.query import QueryRequest
from backend.schemas.retrieval import RetrievalRequest


@pytest.mark.unit
def test_ingestion_request_requires_query_or_documents():
    with pytest.raises(ValidationError):
        IngestionRequest()


@pytest.mark.unit
def test_ingestion_request_accepts_direct_documents():
    req = IngestionRequest(
        documents=[{"title": "Q1 Report", "content": "Revenue grew by 15% year-over-year."}]
    )
    assert len(req.documents) == 1
    assert req.sync_dense is True


@pytest.mark.unit
def test_retrieval_request_rejects_invalid_mode():
    with pytest.raises(ValidationError):
        RetrievalRequest(query="revenue", mode="colbert")  # type: ignore[arg-type]


@pytest.mark.unit
def test_query_request_validates_bounds():
    with pytest.raises(ValidationError):
        QueryRequest(query="", temperature=0.2)
    with pytest.raises(ValidationError):
        QueryRequest(query="valid", temperature=3.5)


@pytest.mark.unit
def test_secret_redaction_filter_masks_api_keys():
    flt = SecretRedactionFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Failed with api_key=sk-1234567890abcdef and token=mysecret_token_value",
        args=(),
        exc_info=None,
    )
    assert flt.filter(record) is True
    assert "sk-1234567890abcdef" not in record.msg
    assert "mysecret_token_value" not in record.msg
    assert "***REDACTED***" in record.msg

