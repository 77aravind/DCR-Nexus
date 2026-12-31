"""Workspace and workspace membership schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, EmailStr, Field


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    slug: str = Field(..., min_length=2, max_length=120, pattern=r"^[a-z0-9-]+$")
    settings: Dict[str, Any] = Field(default_factory=dict)


class WorkspaceUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    status: Optional[Literal["active", "archived"]] = None
    settings: Optional[Dict[str, Any]] = None


class WorkspaceResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    slug: str
    status: str
    settings: Dict[str, Any] = Field(default_factory=dict)
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class WorkspaceMemberAddRequest(BaseModel):
    user_id: uuid.UUID
    role: Literal["workspace_admin", "analyst", "viewer"] = "analyst"


class WorkspaceMemberRoleUpdateRequest(BaseModel):
    role: Literal["workspace_admin", "analyst", "viewer"]


class WorkspaceMemberResponse(BaseModel):
    user_id: uuid.UUID
    email: EmailStr
    full_name: str
    role: str
    created_at: datetime
