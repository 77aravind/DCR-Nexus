"""Workspace management and workspace membership service."""

from __future__ import annotations

import uuid
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.errors import ConflictError, DocumentNotFoundError, ForbiddenError, InvalidInputError
from backend.db.models import (
    AuditLog,
    OrganizationMember,
    Role,
    User,
    Workspace,
    WorkspaceMember,
)
from backend.schemas.workspace import (
    WorkspaceCreateRequest,
    WorkspaceMemberAddRequest,
    WorkspaceMemberResponse,
    WorkspaceMemberRoleUpdateRequest,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)
from backend.services.rbac_service import authorize_organization, authorize_workspace


def _to_ws_response(ws: Workspace) -> WorkspaceResponse:
    return WorkspaceResponse(
        id=ws.id,
        organization_id=ws.organization_id,
        name=ws.name,
        slug=ws.slug,
        status=ws.status,
        settings=dict(ws.settings_json or {}),
        created_by=ws.created_by,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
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
    ws_id: uuid.UUID,
    action: str,
    resource_type: str,
    resource_id: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> None:
    db.add(
        AuditLog(
            actor_user_id=actor.id,
            organization_id=org_id,
            workspace_id=ws_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome="success",
            metadata_json=metadata or {},
        )
    )


class WorkspaceService:
    """CRUD and membership operations for workspaces."""

    def create_workspace(
        self,
        db: Session,
        actor: User,
        organization_id: uuid.UUID,
        payload: WorkspaceCreateRequest,
    ) -> WorkspaceResponse:
        authorize_organization(
            db, user=actor, organization_id=organization_id, required_permission="workspace:create"
        )
        existing = db.execute(
            select(Workspace).where(
                Workspace.organization_id == organization_id,
                Workspace.slug == payload.slug,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("Workspace slug already exists in this organization.")

        ws = Workspace(
            organization_id=organization_id,
            name=payload.name.strip(),
            slug=payload.slug,
            status="active",
            settings_json=dict(payload.settings),
            created_by=actor.id,
        )
        db.add(ws)
        db.flush()

        ws_admin_role = _get_role(db, "workspace_admin")
        db.add(
            WorkspaceMember(
                workspace_id=ws.id,
                user_id=actor.id,
                role_id=ws_admin_role.id,
            )
        )
        _audit(
            db,
            actor=actor,
            org_id=organization_id,
            ws_id=ws.id,
            action="workspace.create",
            resource_type="workspace",
            resource_id=str(ws.id),
        )
        db.flush()
        return _to_ws_response(ws)

    def list_workspaces(
        self, db: Session, actor: User, organization_id: uuid.UUID
    ) -> List[WorkspaceResponse]:
        ctx = authorize_organization(
            db, user=actor, organization_id=organization_id, required_permission="org:read"
        )
        if actor.is_platform_admin or ctx.role_name in ("org_owner", "org_admin"):
            rows = (
                db.execute(
                    select(Workspace).where(Workspace.organization_id == organization_id)
                )
                .scalars()
                .all()
            )
        else:
            rows = (
                db.execute(
                    select(Workspace)
                    .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
                    .where(
                        Workspace.organization_id == organization_id,
                        WorkspaceMember.user_id == actor.id,
                    )
                )
                .scalars()
                .all()
            )
        return [_to_ws_response(w) for w in rows]

    def get_workspace(
        self, db: Session, actor: User, workspace_id: uuid.UUID
    ) -> WorkspaceResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="workspace:read"
        )
        return _to_ws_response(ctx.workspace)  # type: ignore[arg-type]

    def update_workspace(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        payload: WorkspaceUpdateRequest,
    ) -> WorkspaceResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="workspace:update"
        )
        ws = ctx.workspace
        assert ws is not None
        if payload.name is not None:
            ws.name = payload.name.strip()
        if payload.status is not None:
            ws.status = payload.status
        if payload.settings is not None:
            ws.settings_json = dict(payload.settings)
        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=ws.id,
            action="workspace.update",
            resource_type="workspace",
            resource_id=str(ws.id),
        )
        db.flush()
        return _to_ws_response(ws)

    def add_member(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        payload: WorkspaceMemberAddRequest,
    ) -> WorkspaceMemberResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="workspace:members:manage"
        )
        org_member = db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == ctx.organization.id,
                OrganizationMember.user_id == payload.user_id,
                OrganizationMember.status == "active",
            )
        ).scalar_one_or_none()
        if org_member is None:
            raise ForbiddenError("User must be an active member of the parent organization first.")

        existing = db.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == payload.user_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("User is already a member of this workspace.")

        role = _get_role(db, payload.role)
        member = WorkspaceMember(
            workspace_id=workspace_id,
            user_id=payload.user_id,
            role_id=role.id,
        )
        db.add(member)
        target_user = db.execute(select(User).where(User.id == payload.user_id)).scalar_one()
        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="workspace.member.add",
            resource_type="workspace_member",
            resource_id=str(payload.user_id),
            metadata={"role": role.name},
        )
        db.flush()
        return WorkspaceMemberResponse(
            user_id=target_user.id,
            email=target_user.email,
            full_name=target_user.full_name,
            role=role.name,
            created_at=member.created_at,
        )

    def update_member_role(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        target_user_id: uuid.UUID,
        payload: WorkspaceMemberRoleUpdateRequest,
    ) -> WorkspaceMemberResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="workspace:members:manage"
        )
        if target_user_id == actor.id and ctx.role_name not in ("org_owner", "org_admin", "platform_admin"):
            raise ForbiddenError("Users cannot modify their own workspace role.")

        member = db.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == target_user_id,
            )
        ).scalar_one_or_none()
        if member is None:
            raise DocumentNotFoundError("Workspace member not found.")

        role = _get_role(db, payload.role)
        member.role_id = role.id
        target_user = db.execute(select(User).where(User.id == target_user_id)).scalar_one()
        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="workspace.member.role_update",
            resource_type="workspace_member",
            resource_id=str(target_user_id),
            metadata={"role": role.name},
        )
        db.flush()
        return WorkspaceMemberResponse(
            user_id=target_user.id,
            email=target_user.email,
            full_name=target_user.full_name,
            role=role.name,
            created_at=member.created_at,
        )

    def remove_member(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        target_user_id: uuid.UUID,
    ) -> None:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="workspace:members:manage"
        )
        member = db.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == target_user_id,
            )
        ).scalar_one_or_none()
        if member is None:
            raise DocumentNotFoundError("Workspace member not found.")

        db.delete(member)
        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="workspace.member.remove",
            resource_type="workspace_member",
            resource_id=str(target_user_id),
        )
