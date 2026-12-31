"""Organization and membership routes."""

from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user
from backend.db.models import User
from backend.db.session import get_db
from backend.schemas.organization import (
    AcceptInvitationRequest,
    MemberRoleUpdateRequest,
    OrganizationCreateRequest,
    OrganizationInvitationResponse,
    OrganizationInviteRequest,
    OrganizationMemberResponse,
    OrganizationResponse,
    OrganizationUpdateRequest,
)
from backend.services.org_service import OrganizationService

router = APIRouter(prefix="/api/v1", tags=["Organizations"])
_org_service = OrganizationService()


@router.post("/organizations", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
def create_organization(
    payload: OrganizationCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> OrganizationResponse:
    return _org_service.create_organization(db, current_user, payload)


@router.get("/organizations", response_model=List[OrganizationResponse])
def list_organizations(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[OrganizationResponse]:
    return _org_service.list_organizations(db, current_user)


@router.get("/organizations/{organization_id}", response_model=OrganizationResponse)
def get_organization(
    organization_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> OrganizationResponse:
    return _org_service.get_organization(db, current_user, organization_id)


@router.patch("/organizations/{organization_id}", response_model=OrganizationResponse)
def update_organization(
    organization_id: uuid.UUID,
    payload: OrganizationUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> OrganizationResponse:
    return _org_service.update_organization(db, current_user, organization_id, payload)


@router.get("/organizations/{organization_id}/members", response_model=List[OrganizationMemberResponse])
def list_organization_members(
    organization_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[OrganizationMemberResponse]:
    return _org_service.list_members(db, current_user, organization_id)


@router.post(
    "/organizations/{organization_id}/invitations",
    response_model=OrganizationInvitationResponse,
    status_code=status.HTTP_201_CREATED,
)
def invite_member(
    organization_id: uuid.UUID,
    payload: OrganizationInviteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> OrganizationInvitationResponse:
    return _org_service.create_invitation(db, current_user, organization_id, payload)


@router.post("/invitations/accept", response_model=OrganizationMemberResponse)
def accept_invitation(
    payload: AcceptInvitationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> OrganizationMemberResponse:
    return _org_service.accept_invitation(db, current_user, payload.invite_token)


@router.patch(
    "/organizations/{organization_id}/members/{user_id}",
    response_model=OrganizationMemberResponse,
)
def update_member_role(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MemberRoleUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> OrganizationMemberResponse:
    return _org_service.update_member_role(db, current_user, organization_id, user_id, payload)


@router.delete(
    "/organizations/{organization_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_member(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    _org_service.remove_member(db, current_user, organization_id, user_id)
