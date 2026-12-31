"""Organization and membership schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, EmailStr, Field


class OrganizationCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    slug: str = Field(..., min_length=2, max_length=120, pattern=r"^[a-z0-9-]+$")
    settings: Dict[str, Any] = Field(default_factory=dict)


class OrganizationUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    status: Optional[Literal["active", "suspended", "deactivated"]] = None
    settings: Optional[Dict[str, Any]] = None


class OrganizationResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    status: str
    settings: Dict[str, Any] = Field(default_factory=dict)
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class OrganizationMemberResponse(BaseModel):
    user_id: uuid.UUID
    email: EmailStr
    full_name: str
    role: str
    status: str
    joined_at: datetime


class OrganizationInviteRequest(BaseModel):
    email: EmailStr
    role: Literal["org_owner", "org_admin", "workspace_admin", "analyst", "viewer"] = "analyst"


class OrganizationInvitationResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    email: EmailStr
    role: str
    status: str
    expires_at: datetime
    invite_token: Optional[str] = Field(
        default=None,
        description="Returned only at creation time so the caller can deliver it.",
    )


class AcceptInvitationRequest(BaseModel):
    invite_token: str = Field(..., min_length=16)


class MemberRoleUpdateRequest(BaseModel):
    role: Literal["org_owner", "org_admin", "workspace_admin", "analyst", "viewer"]
