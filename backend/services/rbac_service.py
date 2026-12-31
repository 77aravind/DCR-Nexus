"""Server-side RBAC resolution and tenant-scope authorization."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Optional, Set

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.core.errors import DocumentNotFoundError, ForbiddenError
from backend.db.models import (
    AuditLog,
    Organization,
    OrganizationMember,
    Permission,
    Role,
    RolePermission,
    User,
    Workspace,
    WorkspaceMember,
)
from backend.db.session import set_rls_tenant_context


@dataclass(frozen=True)
class TenantContext:
    user: User
    organization: Organization
    workspace: Optional[Workspace]
    role_name: str
    permissions: Set[str]


def _role_permissions(db: Session, role_id: uuid.UUID) -> Set[str]:
    rows = db.execute(
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role_id)
    ).all()
    return {row[0] for row in rows}


def _record_denied_audit(
    db: Session,
    *,
    user: User,
    organization_id: Optional[uuid.UUID],
    workspace_id: Optional[uuid.UUID],
    action: str,
    resource_type: str,
    resource_id: Optional[str],
) -> None:
    db.add(
        AuditLog(
            actor_user_id=user.id,
            organization_id=organization_id,
            workspace_id=workspace_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome="denied",
            metadata_json={},
        )
    )
    db.commit()


def authorize_organization(
    db: Session,
    *,
    user: User,
    organization_id: uuid.UUID,
    required_permission: str,
) -> TenantContext:
    org = db.execute(select(Organization).where(Organization.id == organization_id)).scalar_one_or_none()
    if org is None:
        raise DocumentNotFoundError("Organization not found.")

    set_rls_tenant_context(db, org.id)

    if user.is_platform_admin:
        role = db.execute(select(Role).where(Role.name == "platform_admin")).scalar_one_or_none()
        perms = _role_permissions(db, role.id) if role else {required_permission}
        return TenantContext(
            user=user,
            organization=org,
            workspace=None,
            role_name="platform_admin",
            permissions=perms,
        )

    member = db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user.id,
            OrganizationMember.status == "active",
        )
    ).scalar_one_or_none()

    if member is None:
        _record_denied_audit(
            db,
            user=user,
            organization_id=organization_id,
            workspace_id=None,
            action=required_permission,
            resource_type="organization",
            resource_id=str(organization_id),
        )
        raise ForbiddenError("You do not have access to this organization.")

    if org.status != "active" and required_permission != "org:read":
        raise ForbiddenError("Organization is not active.")

    role = db.execute(select(Role).where(Role.id == member.role_id)).scalar_one()
    perms = _role_permissions(db, role.id)
    if required_permission not in perms:
        _record_denied_audit(
            db,
            user=user,
            organization_id=organization_id,
            workspace_id=None,
            action=required_permission,
            resource_type="organization",
            resource_id=str(organization_id),
        )
        raise ForbiddenError(f"Missing required permission '{required_permission}'.")

    return TenantContext(
        user=user,
        organization=org,
        workspace=None,
        role_name=role.name,
        permissions=perms,
    )


def authorize_workspace(
    db: Session,
    *,
    user: User,
    workspace_id: uuid.UUID,
    required_permission: str,
) -> TenantContext:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        org_id = db.execute(
            text("SELECT resolve_workspace_org_id(:ws_id)"),
            {"ws_id": workspace_id},
        ).scalar_one_or_none()
        if org_id is None:
            raise DocumentNotFoundError("Workspace not found.")
        set_rls_tenant_context(db, org_id)

    ws = db.execute(select(Workspace).where(Workspace.id == workspace_id)).scalar_one_or_none()
    if ws is None:
        raise DocumentNotFoundError("Workspace not found.")

    org = db.execute(select(Organization).where(Organization.id == ws.organization_id)).scalar_one()
    set_rls_tenant_context(db, org.id)

    if user.is_platform_admin:
        role = db.execute(select(Role).where(Role.name == "platform_admin")).scalar_one_or_none()
        perms = _role_permissions(db, role.id) if role else {required_permission}
        return TenantContext(
            user=user,
            organization=org,
            workspace=ws,
            role_name="platform_admin",
            permissions=perms,
        )

    org_member = db.execute(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org.id,
            OrganizationMember.user_id == user.id,
            OrganizationMember.status == "active",
        )
    ).scalar_one_or_none()

    if org_member is None:
        _record_denied_audit(
            db,
            user=user,
            organization_id=org.id,
            workspace_id=ws.id,
            action=required_permission,
            resource_type="workspace",
            resource_id=str(ws.id),
        )
        raise ForbiddenError("You do not have access to this workspace.")

    org_role = db.execute(select(Role).where(Role.id == org_member.role_id)).scalar_one()
    ws_member = db.execute(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws.id,
            WorkspaceMember.user_id == user.id,
        )
    ).scalar_one_or_none()

    # Organization owners and admins have organization-wide workspace visibility/control;
    # otherwise explicit workspace membership is required.
    if ws_member is not None:
        effective_role = db.execute(select(Role).where(Role.id == ws_member.role_id)).scalar_one()
    elif org_role.name in ("org_owner", "org_admin"):
        effective_role = org_role
    else:
        _record_denied_audit(
            db,
            user=user,
            organization_id=org.id,
            workspace_id=ws.id,
            action=required_permission,
            resource_type="workspace",
            resource_id=str(ws.id),
        )
        raise ForbiddenError("You are not a member of this workspace.")

    perms = _role_permissions(db, effective_role.id)
    if required_permission not in perms:
        _record_denied_audit(
            db,
            user=user,
            organization_id=org.id,
            workspace_id=ws.id,
            action=required_permission,
            resource_type="workspace",
            resource_id=str(ws.id),
        )
        raise ForbiddenError(f"Missing required permission '{required_permission}'.")

    return TenantContext(
        user=user,
        organization=org,
        workspace=ws,
        role_name=effective_role.name,
        permissions=perms,
    )
