"""Multipart file upload routes for datasets (and documents in Milestone 3)."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user, get_settings
from backend.core.config import BackendSettings
from backend.db.models import AuditLog, Dataset, Document, IngestionJob, User
from backend.db.session import get_db
from backend.services.rbac_service import authorize_workspace
from backend.services.storage_service import (
    DATASET_EXTENSIONS,
    DOCUMENT_EXTENSIONS,
    build_tenant_object_key,
    get_object_storage,
    stream_upload_with_validation,
)
from backend.workers.tasks import process_dataset_upload_task, process_document_upload_task

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/uploads", tags=["Uploads"])


class DatasetUploadAcceptedResponse(BaseModel):
    dataset_id: uuid.UUID
    job_id: uuid.UUID
    status: str
    original_filename: str
    file_size_bytes: int


class DocumentUploadAcceptedResponse(BaseModel):
    document_id: uuid.UUID
    dcr_doc_id: str
    job_id: uuid.UUID
    status: str
    original_filename: str
    file_size_bytes: int


@router.post(
    "/documents",
    response_model=DocumentUploadAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    workspace_id: uuid.UUID,
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    sync_dense: bool = Form(default=True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> DocumentUploadAcceptedResponse:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="documents:write"
    )
    validated = await stream_upload_with_validation(
        file,
        allowed_extensions=DOCUMENT_EXTENSIONS,
        max_size_mb=settings.max_upload_size_mb,
    )
    document_id = uuid.uuid4()
    dcr_doc_id = str(document_id)
    job_id = uuid.uuid4()
    storage = get_object_storage(settings)

    try:
        raw_key = build_tenant_object_key(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            kind="documents/raw",
            resource_id=document_id,
            filename=validated.original_filename,
        )
        storage.put_stream(raw_key, validated.temp_file, content_type=validated.mime_type)
    finally:
        validated.temp_file.close()

    doc = Document(
        id=document_id,
        organization_id=ctx.organization.id,
        workspace_id=workspace_id,
        uploaded_by=current_user.id,
        dcr_doc_id=dcr_doc_id,
        title=(title or validated.original_filename).strip(),
        source_type=validated.extension.lstrip("."),
        source_uri=f"{storage.bucket_name}/{raw_key}",
        content_hash=validated.sha256,
        storage_bucket=storage.bucket_name,
        storage_key=raw_key,
        original_filename=validated.original_filename,
        mime_type=validated.mime_type,
        file_size_bytes=validated.size_bytes,
        status="active",
        processing_status="queued",
        metadata_json={"sha256": validated.sha256},
    )
    job = IngestionJob(
        id=job_id,
        organization_id=ctx.organization.id,
        workspace_id=workspace_id,
        created_by=current_user.id,
        resource_type="document",
        resource_id=document_id,
        status="queued",
        progress_pct=0,
        stage="queued",
    )
    db.add(doc)
    db.add(job)
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            action="document.upload",
            resource_type="document",
            resource_id=str(document_id),
            outcome="success",
            metadata_json={"filename": validated.original_filename, "size_bytes": validated.size_bytes},
        )
    )
    db.commit()

    process_document_upload_task.delay(
        str(job_id),
        str(ctx.organization.id),
        str(workspace_id),
        str(document_id),
        sync_dense,
    )

    return DocumentUploadAcceptedResponse(
        document_id=document_id,
        dcr_doc_id=dcr_doc_id,
        job_id=job_id,
        status="queued",
        original_filename=validated.original_filename,
        file_size_bytes=validated.size_bytes,
    )


@router.post(
    "/datasets",
    response_model=DatasetUploadAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_dataset(
    workspace_id: uuid.UUID,
    file: UploadFile = File(...),
    name: Optional[str] = Form(default=None),
    sheet_name: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> DatasetUploadAcceptedResponse:
    ctx = authorize_workspace(
        db, user=current_user, workspace_id=workspace_id, required_permission="datasets:write"
    )
    validated = await stream_upload_with_validation(
        file,
        allowed_extensions=DATASET_EXTENSIONS,
        max_size_mb=settings.max_upload_size_mb,
    )
    dataset_id = uuid.uuid4()
    job_id = uuid.uuid4()
    storage = get_object_storage(settings)

    try:
        raw_key = build_tenant_object_key(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            kind="datasets/raw",
            resource_id=dataset_id,
            filename=validated.original_filename,
        )
        storage.put_stream(raw_key, validated.temp_file, content_type=validated.mime_type)
    finally:
        validated.temp_file.close()

    ds = Dataset(
        id=dataset_id,
        organization_id=ctx.organization.id,
        workspace_id=workspace_id,
        uploaded_by=current_user.id,
        name=(name or validated.original_filename).strip(),
        source_type=validated.extension.lstrip("."),
        storage_ref=f"{storage.bucket_name}/{raw_key}",
        storage_bucket=storage.bucket_name,
        storage_key=raw_key,
        original_filename=validated.original_filename,
        mime_type=validated.mime_type,
        file_size_bytes=validated.size_bytes,
        status="active",
        processing_status="queued",
        metadata_json={"sha256": validated.sha256},
    )
    job = IngestionJob(
        id=job_id,
        organization_id=ctx.organization.id,
        workspace_id=workspace_id,
        created_by=current_user.id,
        resource_type="dataset",
        resource_id=dataset_id,
        status="queued",
        progress_pct=0,
        stage="queued",
    )
    db.add(ds)
    db.add(job)
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            action="dataset.upload",
            resource_type="dataset",
            resource_id=str(dataset_id),
            outcome="success",
            metadata_json={"filename": validated.original_filename, "size_bytes": validated.size_bytes},
        )
    )
    db.commit()

    process_dataset_upload_task.delay(
        str(job_id),
        str(ctx.organization.id),
        str(workspace_id),
        str(dataset_id),
        sheet_name,
    )

    return DatasetUploadAcceptedResponse(
        dataset_id=dataset_id,
        job_id=job_id,
        status="queued",
        original_filename=validated.original_filename,
        file_size_bytes=validated.size_bytes,
    )
