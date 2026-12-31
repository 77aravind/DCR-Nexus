"""Common health and error schemas."""

from __future__ import annotations

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Dict[str, Any] = Field(default_factory=dict)
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class HealthResponse(BaseModel):
    status: str = Field(..., description="Overall service status, e.g. 'ok'.")
    service: str
    version: str
    environment: str


class DependencyStatus(BaseModel):
    name: str
    available: bool
    detail: Optional[str] = None


class ReadinessResponse(BaseModel):
    status: str = Field(..., description="'ready' or 'degraded'.")
    dependencies: Dict[str, DependencyStatus]

