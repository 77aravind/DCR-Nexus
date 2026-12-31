"""Tenant-aware Document and Dataset metadata schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field


class DocumentRegisterRequest(BaseModel):
    dcr_doc_id: Optional[str] = Field(default=None, max_length=128)
    title: str = Field(..., min_length=1, max_length=500)
    source_type: str = Field(default="direct_upload", max_length=64)
    source_uri: Optional[str] = Field(default=None, max_length=1024)
    content_hash: Optional[str] = Field(default=None, max_length=128)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class DocumentUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=500)
    status: Optional[Literal["active", "archived"]] = None
    metadata: Optional[Dict[str, Any]] = None


class DocumentResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    workspace_id: uuid.UUID
    uploaded_by: uuid.UUID
    dcr_doc_id: str
    title: str
    source_type: str
    source_uri: Optional[str] = None
    content_hash: Optional[str] = None
    status: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class DatasetRegisterRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=300)
    source_type: str = Field(default="csv", max_length=64)
    storage_ref: Optional[str] = Field(default=None, max_length=1024)
    row_count: Optional[int] = Field(default=None, ge=0)
    schema_info: Dict[str, Any] = Field(default_factory=dict)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class DatasetUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=300)
    row_count: Optional[int] = Field(default=None, ge=0)
    schema_info: Optional[Dict[str, Any]] = None
    status: Optional[Literal["active", "archived"]] = None
    metadata: Optional[Dict[str, Any]] = None


class DatasetResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    workspace_id: uuid.UUID
    uploaded_by: uuid.UUID
    name: str
    source_type: str
    storage_ref: Optional[str] = None
    row_count: Optional[int] = None
    schema_info: Dict[str, Any] = Field(default_factory=dict)
    status: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
