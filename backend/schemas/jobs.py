"""Persistent IngestionJob schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class IngestionJobDetailResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    workspace_id: uuid.UUID
    created_by: uuid.UUID
    resource_type: str
    resource_id: uuid.UUID
    status: str
    progress_pct: int
    stage: str
    error_message: Optional[str] = None
    attempts: int
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
