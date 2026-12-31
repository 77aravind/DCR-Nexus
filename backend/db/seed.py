"""Idempotent RBAC role and permission seeder."""

from __future__ import annotations

from typing import Dict, List, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models.rbac import Permission, Role, RolePermission

PERMISSIONS: List[Tuple[str, str]] = [
    ("platform:manage", "Platform-wide administration and organization oversight"),
    ("org:read", "View organization details and members"),
    ("org:update", "Update organization settings and metadata"),
    ("org:delete", "Suspend or deactivate an organization"),
    ("org:members:manage", "Invite, update, and remove organization members"),
    ("org:audit:read", "View organization audit logs"),
    ("org:usage:read", "View organization usage records"),
    ("workspace:create", "Create workspaces within an organization"),
    ("workspace:read", "View workspace details and settings"),
    ("workspace:update", "Update workspace settings or archive workspace"),
    ("workspace:members:manage", "Add, update, and remove workspace members"),
    ("workspace:usage:read", "View workspace usage records"),
    ("documents:read", "View authorized documents and metadata"),
    ("documents:write", "Register, update, and ingest documents"),
    ("documents:delete", "Archive or delete documents"),
    ("datasets:read", "View authorized datasets and metadata"),
    ("datasets:write", "Register and update datasets"),
    ("datasets:delete", "Archive or delete datasets"),
    ("dcr:query", "Execute DCR retrieval and RAG queries"),
]

ROLE_DEFINITIONS: Dict[str, Tuple[str, str, List[str]]] = {
    "platform_admin": (
        "platform",
        "Platform-level administrator with cross-organization oversight",
        [code for code, _ in PERMISSIONS],
    ),
    "org_owner": (
        "organization",
        "Full control over an organization, its members, and workspaces",
        [
            "org:read",
            "org:update",
            "org:delete",
            "org:members:manage",
            "org:audit:read",
            "org:usage:read",
            "workspace:create",
            "workspace:read",
            "workspace:update",
            "workspace:members:manage",
            "workspace:usage:read",
            "documents:read",
            "documents:write",
            "documents:delete",
            "datasets:read",
            "datasets:write",
            "datasets:delete",
            "dcr:query",
        ],
    ),
    "org_admin": (
        "organization",
        "Manage organization members, workspaces, and view activity",
        [
            "org:read",
            "org:update",
            "org:members:manage",
            "org:audit:read",
            "org:usage:read",
            "workspace:create",
            "workspace:read",
            "workspace:update",
            "workspace:members:manage",
            "workspace:usage:read",
            "documents:read",
            "documents:write",
            "documents:delete",
            "datasets:read",
            "datasets:write",
            "datasets:delete",
            "dcr:query",
        ],
    ),
    "workspace_admin": (
        "workspace",
        "Manage an assigned workspace, its members, and resources",
        [
            "workspace:read",
            "workspace:update",
            "workspace:members:manage",
            "workspace:usage:read",
            "documents:read",
            "documents:write",
            "documents:delete",
            "datasets:read",
            "datasets:write",
            "datasets:delete",
            "dcr:query",
        ],
    ),
    "analyst": (
        "workspace",
        "Access permitted data, register resources, and run DCR queries",
        [
            "workspace:read",
            "documents:read",
            "documents:write",
            "datasets:read",
            "datasets:write",
            "dcr:query",
        ],
    ),
    "viewer": (
        "workspace",
        "Read-only access to permitted workspace resources",
        [
            "workspace:read",
            "documents:read",
            "datasets:read",
        ],
    ),
}


def seed_rbac(db: Session) -> None:
    """Create missing system roles, permissions, and role-permission mappings."""
    existing_perms = {
        p.code: p for p in db.execute(select(Permission)).scalars().all()
    }
    for code, desc in PERMISSIONS:
        if code not in existing_perms:
            perm = Permission(code=code, description=desc)
            db.add(perm)
            existing_perms[code] = perm
    db.flush()

    existing_roles = {
        r.name: r for r in db.execute(select(Role)).scalars().all()
    }
    for role_name, (scope, desc, perm_codes) in ROLE_DEFINITIONS.items():
        role = existing_roles.get(role_name)
        if role is None:
            role = Role(name=role_name, scope=scope, description=desc, is_system=True)
            db.add(role)
            db.flush()
            existing_roles[role_name] = role

        current_perm_ids = {
            rp.permission_id
            for rp in db.execute(
                select(RolePermission).where(RolePermission.role_id == role.id)
            )
            .scalars()
            .all()
        }
        for code in perm_codes:
            perm = existing_perms[code]
            if perm.id not in current_perm_ids:
                db.add(RolePermission(role_id=role.id, permission_id=perm.id))
                current_perm_ids.add(perm.id)
    db.flush()
