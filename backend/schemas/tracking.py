"""Audit log and usage tracking response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class AuditLogResponse(BaseModel):
    id: uuid.UUID
    actor_user_id: Optional[uuid.UUID] = None
    organization_id: Optional[uuid.UUID] = None
    workspace_id: Optional[uuid.UUID] = None
    action: str
    resource_type: str
    resource_id: Optional[str] = None
    outcome: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class UsageRecordResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    workspace_id: Optional[uuid.UUID] = None
    user_id: Optional[uuid.UUID] = None
    event_type: str
    provider: Optional[str] = None
    model: Optional[str] = None
    input_tokens: int
    output_tokens: int
    total_tokens: int
    tokens_estimated: bool
    estimated_cost_usd: Optional[float] = None
    latency_ms: Optional[float] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class UsageSummaryResponse(BaseModel):
    organization_id: uuid.UUID
    workspace_id: Optional[uuid.UUID] = None
    total_events: int
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    total_estimated_cost_usd: Optional[float] = None
    records: List[UsageRecordResponse] = Field(default_factory=list)
