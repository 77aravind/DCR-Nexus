"""Tenant-isolated DCR ingestion, retrieval, and query endpoints."""

from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user, get_tenant_dcr_registry
from backend.db.models import AuditLog, Document, UsageRecord, User
from backend.db.session import get_db
from backend.schemas.ingestion import IngestionJobResponse, IngestionRequest
from backend.schemas.query import QueryRequest, QueryResponse
from backend.schemas.retrieval import RetrievalRequest, RetrievalResponse
from backend.services.rbac_service import authorize_workspace
from backend.services.tenant_dcr_registry import TenantDCRRegistry

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["Tenant DCR"])


def _authorized_dcr_doc_ids(
    db: Session,
    organization_id: uuid.UUID,
    workspace_id: uuid.UUID,
    requested_doc_ids: List[str] | None = None,
) -> List[str]:
    rows = db.execute(
        select(Document.dcr_doc_id).where(
            Document.organization_id == organization_id,
            Document.workspace_id == workspace_id,
            Document.status == "active",
        )
    ).all()
    allowed = {row[0] for row in rows}
    if requested_doc_ids is not None:
        return [d for d in requested_doc_ids if d in allowed]
    return list(allowed)


@router.post("/ingestion", response_model=IngestionJobResponse, status_code=status.HTTP_201_CREATED)
def ingest_workspace_documents(
    workspace_id: uuid.UUID,
    payload: IngestionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    registry: TenantDCRRegistry = Depends(get_tenant_dcr_registry),
) -> IngestionJobResponse:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="documents:write"
    )
    service = registry.get_service(ctx.organization.id, workspace_id)
    job = service.ingest(
        payload,
        tenant_metadata={
            "organization_id": str(ctx.organization.id),
            "workspace_id": str(workspace_id),
        },
    )

    # Register/ensure PostgreSQL Document records for ingested doc_ids
    existing_dcr_ids = {
        row[0]
        for row in db.execute(
            select(Document.dcr_doc_id).where(
                Document.organization_id == ctx.organization.id,
                Document.workspace_id == workspace_id,
                Document.status == "active",
            )
        ).all()
    }
    doc_titles = {
        (d.doc_id or ""): d.title
        for d in (payload.documents or [])
        if d.doc_id
    }
    for dcr_id in job.doc_ids:
        if dcr_id not in existing_dcr_ids:
            db.add(
                Document(
                    organization_id=ctx.organization.id,
                    workspace_id=workspace_id,
                    uploaded_by=current_user.id,
                    dcr_doc_id=dcr_id,
                    title=doc_titles.get(dcr_id, f"Ingested Document ({dcr_id[:8]})"),
                    source_type="gateway_query" if payload.query else "direct_upload",
                    status="active",
                    metadata_json={"job_id": job.job_id},
                )
            )

    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            action="dcr.ingest",
            resource_type="ingestion_job",
            resource_id=job.job_id,
            outcome="success",
            metadata_json={"chunks_produced": job.chunks_produced},
        )
    )
    db.add(
        UsageRecord(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            user_id=current_user.id,
            event_type="ingestion",
            latency_ms=sum(job.latency_ms.values()) if job.latency_ms else None,
            metadata_json={"chunks_produced": job.chunks_produced, "doc_count": len(job.doc_ids)},
        )
    )
    db.flush()
    return job


@router.get("/ingestion/{job_id}", response_model=IngestionJobResponse)
def get_workspace_ingestion_job(
    workspace_id: uuid.UUID,
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    registry: TenantDCRRegistry = Depends(get_tenant_dcr_registry),
) -> IngestionJobResponse:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="documents:read"
    )
    service = registry.get_service(ctx.organization.id, workspace_id)
    return service.get_ingestion_job(job_id)


@router.post("/retrieval", response_model=RetrievalResponse)
def retrieve_workspace_documents(
    workspace_id: uuid.UUID,
    payload: RetrievalRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    registry: TenantDCRRegistry = Depends(get_tenant_dcr_registry),
) -> RetrievalResponse:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="dcr:query"
    )
    allowed_ids = _authorized_dcr_doc_ids(
        db, ctx.organization.id, workspace_id, payload.doc_ids
    )
    service = registry.get_service(ctx.organization.id, workspace_id)
    res = service.retrieve(payload, allowed_doc_ids_override=allowed_ids)

    db.add(
        UsageRecord(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            user_id=current_user.id,
            event_type="retrieval",
            latency_ms=res.latency_ms.get("retrieval_ms"),
            metadata_json={"mode": payload.mode, "total_hits": res.total_hits},
        )
    )
    db.flush()
    return res


@router.post("/query", response_model=QueryResponse)
def query_workspace_dcr(
    workspace_id: uuid.UUID,
    payload: QueryRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    registry: TenantDCRRegistry = Depends(get_tenant_dcr_registry),
) -> QueryResponse:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="dcr:query"
    )
    allowed_ids = _authorized_dcr_doc_ids(db, ctx.organization.id, workspace_id)
    service = registry.get_service(ctx.organization.id, workspace_id)
    res = service.query(payload, allowed_doc_ids_override=allowed_ids)

    db.add(
        UsageRecord(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            user_id=current_user.id,
            event_type="dcr_query",
            provider=res.provider,
            model=res.model,
            input_tokens=res.tokens.input_tokens,
            output_tokens=res.tokens.output_tokens,
            total_tokens=res.tokens.total_tokens,
            tokens_estimated=res.tokens.tokens_estimated,
            estimated_cost_usd=res.estimated_cost_usd,
            latency_ms=res.latency.total_ms,
            metadata_json={"evidence_count": len(res.evidence)},
        )
    )
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            action="dcr.query",
            resource_type="workspace",
            resource_id=str(workspace_id),
            outcome="success",
            metadata_json={"model": res.model, "evidence_count": len(res.evidence)},
        )
    )
    db.flush()
    return res
