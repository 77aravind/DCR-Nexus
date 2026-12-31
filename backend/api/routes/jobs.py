"""Persistent workspace ingestion job status routes."""

from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user
from backend.core.errors import DocumentNotFoundError
from backend.db.models import IngestionJob, User
from backend.db.session import get_db
from backend.schemas.jobs import IngestionJobDetailResponse
from backend.services.rbac_service import authorize_workspace

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/jobs", tags=["Ingestion Jobs"])


def _to_job_response(job: IngestionJob) -> IngestionJobDetailResponse:
    return IngestionJobDetailResponse(
        id=job.id,
        organization_id=job.organization_id,
        workspace_id=job.workspace_id,
        created_by=job.created_by,
        resource_type=job.resource_type,
        resource_id=job.resource_id,
        status=job.status,
        progress_pct=job.progress_pct,
        stage=job.stage,
        error_message=job.error_message,
        attempts=job.attempts,
        started_at=job.started_at,
        completed_at=job.completed_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.get("", response_model=List[IngestionJobDetailResponse])
def list_workspace_jobs(
    workspace_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[IngestionJobDetailResponse]:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="documents:read"
    )
    rows = (
        db.execute(
            select(IngestionJob)
            .where(
                IngestionJob.organization_id == ctx.organization.id,
                IngestionJob.workspace_id == workspace_id,
            )
            .order_by(IngestionJob.created_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return [_to_job_response(r) for r in rows]


@router.get("/{job_id}", response_model=IngestionJobDetailResponse)
def get_workspace_job(
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> IngestionJobDetailResponse:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="documents:read"
    )
    job = db.execute(
        select(IngestionJob).where(
            IngestionJob.id == job_id,
            IngestionJob.organization_id == ctx.organization.id,
            IngestionJob.workspace_id == workspace_id,
        )
    ).scalar_one_or_none()
    if job is None:
        raise DocumentNotFoundError("Ingestion job not found in this workspace.")
    return _to_job_response(job)
