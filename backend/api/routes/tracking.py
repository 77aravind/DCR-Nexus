"""Organization audit log and organization/workspace usage routes."""

from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user
from backend.db.models import AuditLog, UsageRecord, User
from backend.db.session import get_db
from backend.schemas.tracking import AuditLogResponse, UsageRecordResponse, UsageSummaryResponse
from backend.services.rbac_service import authorize_organization, authorize_workspace

router = APIRouter(prefix="/api/v1", tags=["Audit & Usage"])


def _build_usage_summary(
    records: List[UsageRecord],
    *,
    organization_id: uuid.UUID,
    workspace_id: Optional[uuid.UUID] = None,
) -> UsageSummaryResponse:
    items = [
        UsageRecordResponse(
            id=r.id,
            organization_id=r.organization_id,
            workspace_id=r.workspace_id,
            user_id=r.user_id,
            event_type=r.event_type,
            provider=r.provider,
            model=r.model,
            input_tokens=r.input_tokens,
            output_tokens=r.output_tokens,
            total_tokens=r.total_tokens,
            tokens_estimated=r.tokens_estimated,
            estimated_cost_usd=r.estimated_cost_usd,
            latency_ms=r.latency_ms,
            metadata=dict(r.metadata_json or {}),
            created_at=r.created_at,
        )
        for r in records
    ]
    costs = [r.estimated_cost_usd for r in records if r.estimated_cost_usd is not None]
    return UsageSummaryResponse(
        organization_id=organization_id,
        workspace_id=workspace_id,
        total_events=len(records),
        total_input_tokens=sum(r.input_tokens for r in records),
        total_output_tokens=sum(r.output_tokens for r in records),
        total_tokens=sum(r.total_tokens for r in records),
        total_estimated_cost_usd=sum(costs) if costs else None,
        records=items,
    )


@router.get("/organizations/{organization_id}/audit-logs", response_model=List[AuditLogResponse])
def list_organization_audit_logs(
    organization_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[AuditLogResponse]:
    authorize_organization(
        db, user=current_user, organization_id=organization_id, required_permission="org:audit:read"
    )
    rows = (
        db.execute(
            select(AuditLog)
            .where(AuditLog.organization_id == organization_id)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return [
        AuditLogResponse(
            id=r.id,
            actor_user_id=r.actor_user_id,
            organization_id=r.organization_id,
            workspace_id=r.workspace_id,
            action=r.action,
            resource_type=r.resource_type,
            resource_id=r.resource_id,
            outcome=r.outcome,
            metadata=dict(r.metadata_json or {}),
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/organizations/{organization_id}/usage", response_model=UsageSummaryResponse)
def get_organization_usage(
    organization_id: uuid.UUID,
    limit: int = Query(default=500, ge=1, le=2000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UsageSummaryResponse:
    authorize_organization(
        db, user=current_user, organization_id=organization_id, required_permission="org:usage:read"
    )
    rows = (
        db.execute(
            select(UsageRecord)
            .where(UsageRecord.organization_id == organization_id)
            .order_by(UsageRecord.created_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return _build_usage_summary(rows, organization_id=organization_id)


@router.get("/workspaces/{workspace_id}/usage", response_model=UsageSummaryResponse)
def get_workspace_usage(
    workspace_id: uuid.UUID,
    limit: int = Query(default=500, ge=1, le=2000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UsageSummaryResponse:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="workspace:usage:read"
    )
    rows = (
        db.execute(
            select(UsageRecord)
            .where(
                UsageRecord.organization_id == ctx.organization.id,
                UsageRecord.workspace_id == workspace_id,
            )
            .order_by(UsageRecord.created_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return _build_usage_summary(rows, organization_id=ctx.organization.id, workspace_id=workspace_id)
