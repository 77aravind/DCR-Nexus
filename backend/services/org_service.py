"""Organization management, invitations, and membership service."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.errors import ConflictError, DocumentNotFoundError, ForbiddenError, InvalidInputError
from backend.core.security import hash_refresh_token
from backend.db.models import (
    AuditLog,
    Organization,
    OrganizationInvitation,
    OrganizationMember,
    Role,
    User,
)
from backend.schemas.organization import (
    MemberRoleUpdateRequest,
    OrganizationCreateRequest,
    OrganizationInvitationResponse,
    OrganizationInviteRequest,
    OrganizationMemberResponse,
    OrganizationResponse,
    OrganizationUpdateRequest,
)
from backend.services.rbac_service import authorize_organization


def _to_org_response(org: Organization) -> OrganizationResponse:
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        status=org.status,
        settings=dict(org.settings_json or {}),
        created_by=org.created_by,
        created_at=org.created_at,
        updated_at=org.updated_at,
    )


def _get_role(db: Session, name: str) -> Role:
    role = db.execute(select(Role).where(Role.name == name)).scalar_one_or_none()
    if role is None:
        raise InvalidInputError(f"Unknown role '{name}'.")
    return role


def _audit(
    db: Session,
    *,
    actor: User,
    org_id: uuid.UUID,
    action: str,
    resource_type: str,
    resource_id: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> None:
    db.add(
        AuditLog(
            actor_user_id=actor.id,
            organization_id=org_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome="success",
            metadata_json=metadata or {},
        )
    )


class OrganizationService:
    """CRUD and membership operations for organizations."""

    def create_organization(
        self, db: Session, actor: User, payload: OrganizationCreateRequest
    ) -> OrganizationResponse:
        existing = db.execute(
            select(Organization).where(Organization.slug == payload.slug)
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("Organization slug already exists.")

        org = Organization(
            name=payload.name.strip(),
            slug=payload.slug,
            status="active",
            settings_json=dict(payload.settings),
            created_by=actor.id,
        )
        db.add(org)
        db.flush()

        owner_role = _get_role(db, "org_owner")
        db.add(
            OrganizationMember(
                organization_id=org.id,
                user_id=actor.id,
                role_id=owner_role.id,
                status="active",
            )
        )
        _audit(
            db,
            actor=actor,
            org_id=org.id,
            action="organization.create",
            resource_type="organization",
            resource_id=str(org.id),
        )
        db.flush()
        return _to_org_response(org)

    def list_organizations(self, db: Session, actor: User) -> List[OrganizationResponse]:
        if actor.is_platform_admin:
            orgs = db.execute(select(Organization)).scalars().all()
        else:
            orgs = (
                db.execute(
                    select(Organization)
                    .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
                    .where(
                        OrganizationMember.user_id == actor.id,
                        OrganizationMember.status == "active",
                    )
                )
                .scalars()
                .all()
            )
        return [_to_org_response(o) for o in orgs]

    def get_organization(
        self, db: Session, actor: User, organization_id: uuid.UUID
    ) -> OrganizationResponse:
        ctx = authorize_organization(
            db, user=actor, organization_id=organization_id, required_permission="org:read"
        )
        return _to_org_response(ctx.organization)

    def update_organization(
        self,
        db: Session,
        actor: User,
        organization_id: uuid.UUID,
        payload: OrganizationUpdateRequest,
    ) -> OrganizationResponse:
        perm = "org:delete" if payload.status in ("suspended", "deactivated") else "org:update"
        ctx = authorize_organization(
            db, user=actor, organization_id=organization_id, required_permission=perm
        )
        org = ctx.organization
        if payload.name is not None:
            org.name = payload.name.strip()
        if payload.status is not None:
            org.status = payload.status
        if payload.settings is not None:
            org.settings_json = dict(payload.settings)
        _audit(
            db,
            actor=actor,
            org_id=org.id,
            action="organization.update",
            resource_type="organization",
            resource_id=str(org.id),
        )
        db.flush()
        return _to_org_response(org)

    def list_members(
        self, db: Session, actor: User, organization_id: uuid.UUID
    ) -> List[OrganizationMemberResponse]:
        authorize_organization(
            db, user=actor, organization_id=organization_id, required_permission="org:read"
        )
        rows = db.execute(
            select(OrganizationMember, User, Role)
            .join(User, User.id == OrganizationMember.user_id)
            .join(Role, Role.id == OrganizationMember.role_id)
            .where(OrganizationMember.organization_id == organization_id)
        ).all()
        return [
            OrganizationMemberResponse(
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                role=role.name,
                status=member.status,
                joined_at=member.joined_at,
            )
            for member, user, role in rows
        ]

    def create_invitation(
        self,
        db: Session,
        actor: User,
        organization_id: uuid.UUID,
        payload: OrganizationInviteRequest,
    ) -> OrganizationInvitationResponse:
        ctx = authorize_organization(
            db, user=actor, organization_id=organization_id, required_permission="org:members:manage"
        )
        if payload.role == "org_owner" and ctx.role_name not in ("org_owner", "platform_admin"):
            raise ForbiddenError("Only an organization owner can invite another owner.")

        role = _get_role(db, payload.role)
        raw_token = secrets.token_urlsafe(32)
        inv = OrganizationInvitation(
            organization_id=organization_id,
            email=payload.email.strip().lower(),
            role_id=role.id,
            token_hash=hash_refresh_token(raw_token),
            invited_by=actor.id,
            status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
        )
        db.add(inv)
        _audit(
            db,
            actor=actor,
            org_id=organization_id,
            action="organization.invite",
            resource_type="organization_invitation",
            resource_id=str(inv.id),
            metadata={"email": inv.email, "role": role.name},
        )
        db.flush()
        return OrganizationInvitationResponse(
            id=inv.id,
            organization_id=inv.organization_id,
            email=inv.email,
            role=role.name,
            status=inv.status,
            expires_at=inv.expires_at,
            invite_token=raw_token,
        )

    def accept_invitation(
        self, db: Session, actor: User, invite_token: str
    ) -> OrganizationMemberResponse:
        token_hash = hash_refresh_token(invite_token)
        inv = db.execute(
            select(OrganizationInvitation).where(OrganizationInvitation.token_hash == token_hash)
        ).scalar_one_or_none()
        if inv is None or inv.status != "pending":
            raise DocumentNotFoundError("Invitation not found or no longer pending.")

        exp = inv.expires_at if inv.expires_at.tzinfo else inv.expires_at.replace(tzinfo=timezone.utc)
        if exp <= datetime.now(timezone.utc):
            inv.status = "expired"
            raise InvalidInputError("Invitation has expired.")

        if inv.email != actor.email.lower():
            raise ForbiddenError("Invitation email does not match the authenticated user.")

        existing = db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == inv.organization_id,
                OrganizationMember.user_id == actor.id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("User is already a member of this organization.")

        member = OrganizationMember(
            organization_id=inv.organization_id,
            user_id=actor.id,
            role_id=inv.role_id,
            status="active",
        )
        inv.status = "accepted"
        db.add(member)
        role = db.execute(select(Role).where(Role.id == inv.role_id)).scalar_one()
        _audit(
            db,
            actor=actor,
            org_id=inv.organization_id,
            action="organization.invite.accept",
            resource_type="organization_member",
            resource_id=str(actor.id),
        )
        db.flush()
        return OrganizationMemberResponse(
            user_id=actor.id,
            email=actor.email,
            full_name=actor.full_name,
            role=role.name,
            status=member.status,
            joined_at=member.joined_at,
        )

    def update_member_role(
        self,
        db: Session,
        actor: User,
        organization_id: uuid.UUID,
        target_user_id: uuid.UUID,
        payload: MemberRoleUpdateRequest,
    ) -> OrganizationMemberResponse:
        ctx = authorize_organization(
            db, user=actor, organization_id=organization_id, required_permission="org:members:manage"
        )
        if target_user_id == actor.id and not actor.is_platform_admin:
            raise ForbiddenError("Users cannot modify their own organization role.")

        member = db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == target_user_id,
            )
        ).scalar_one_or_none()
        if member is None:
            raise DocumentNotFoundError("Organization member not found.")

        current_role = db.execute(select(Role).where(Role.id == member.role_id)).scalar_one()
        if (
            (current_role.name == "org_owner" or payload.role == "org_owner")
            and ctx.role_name not in ("org_owner", "platform_admin")
        ):
            raise ForbiddenError("Only an organization owner can assign or modify owner roles.")

        new_role = _get_role(db, payload.role)
        member.role_id = new_role.id
        target_user = db.execute(select(User).where(User.id == target_user_id)).scalar_one()
        _audit(
            db,
            actor=actor,
            org_id=organization_id,
            action="organization.member.role_update",
            resource_type="organization_member",
            resource_id=str(target_user_id),
            metadata={"old_role": current_role.name, "new_role": new_role.name},
        )
        db.flush()
        return OrganizationMemberResponse(
            user_id=target_user.id,
            email=target_user.email,
            full_name=target_user.full_name,
            role=new_role.name,
            status=member.status,
            joined_at=member.joined_at,
        )

    def remove_member(
        self,
        db: Session,
        actor: User,
        organization_id: uuid.UUID,
        target_user_id: uuid.UUID,
    ) -> None:
        ctx = authorize_organization(
            db, user=actor, organization_id=organization_id, required_permission="org:members:manage"
        )
        member = db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == target_user_id,
            )
        ).scalar_one_or_none()
        if member is None:
            raise DocumentNotFoundError("Organization member not found.")

        target_role = db.execute(select(Role).where(Role.id == member.role_id)).scalar_one()
        if target_role.name == "org_owner" and ctx.role_name not in ("org_owner", "platform_admin"):
            raise ForbiddenError("Only an organization owner can remove another owner.")

        db.delete(member)
        _audit(
            db,
            actor=actor,
            org_id=organization_id,
            action="organization.member.remove",
            resource_type="organization_member",
            resource_id=str(target_user_id),
        )
