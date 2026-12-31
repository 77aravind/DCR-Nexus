"""Tenant-aware Document and Dataset metadata routes."""

from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user, get_settings, get_tenant_dcr_registry
from backend.core.config import BackendSettings
from backend.db.models import User
from backend.db.session import get_db
from backend.schemas.resources import (
    DatasetRegisterRequest,
    DatasetResponse,
    DatasetUpdateRequest,
    DocumentRegisterRequest,
    DocumentResponse,
    DocumentUpdateRequest,
)
from backend.services.resource_service import ResourceService
from backend.services.tenant_dcr_registry import TenantDCRRegistry

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["Documents & Datasets"])
_resource_service = ResourceService()


@router.post("/documents", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
def register_document(
    workspace_id: uuid.UUID,
    payload: DocumentRegisterRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentResponse:
    return _resource_service.register_document(db, current_user, workspace_id, payload)


@router.get("/documents", response_model=List[DocumentResponse])
def list_documents(
    workspace_id: uuid.UUID,
    include_archived: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[DocumentResponse]:
    return _resource_service.list_documents(db, current_user, workspace_id, include_archived)


@router.get("/documents/{document_id}", response_model=DocumentResponse)
def get_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentResponse:
    return _resource_service.get_document(db, current_user, workspace_id, document_id)


@router.patch("/documents/{document_id}", response_model=DocumentResponse)
def update_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    payload: DocumentUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentResponse:
    return _resource_service.update_document(db, current_user, workspace_id, document_id, payload)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    registry: TenantDCRRegistry = Depends(get_tenant_dcr_registry),
    settings: BackendSettings = Depends(get_settings),
) -> None:
    _resource_service.delete_document(
        db, current_user, workspace_id, document_id, registry=registry, settings=settings
    )


@router.post("/documents/{document_id}/archive", response_model=DocumentResponse)
def archive_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentResponse:
    return _resource_service.archive_document(db, current_user, workspace_id, document_id)


@router.post("/documents/{document_id}/restore", response_model=DocumentResponse)
def restore_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentResponse:
    return _resource_service.restore_document(db, current_user, workspace_id, document_id)


@router.get("/documents/{document_id}/download-url")
def get_document_download_url(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> dict:
    return _resource_service.get_document_download_url(
        db, current_user, workspace_id, document_id, settings=settings
    )


@router.get("/documents/{document_id}/content")
def get_document_content(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> Response:
    raw_bytes, filename, media_type = _resource_service.get_document_content(
        db, current_user, workspace_id, document_id, settings=settings
    )
    safe_name = filename.replace('"', "")
    return Response(
        content=raw_bytes,
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@router.post("/datasets", response_model=DatasetResponse, status_code=status.HTTP_201_CREATED)
def register_dataset(
    workspace_id: uuid.UUID,
    payload: DatasetRegisterRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetResponse:
    return _resource_service.register_dataset(db, current_user, workspace_id, payload)


@router.get("/datasets", response_model=List[DatasetResponse])
def list_datasets(
    workspace_id: uuid.UUID,
    include_archived: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[DatasetResponse]:
    return _resource_service.list_datasets(db, current_user, workspace_id, include_archived)


@router.get("/datasets/{dataset_id}", response_model=DatasetResponse)
def get_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetResponse:
    return _resource_service.get_dataset(db, current_user, workspace_id, dataset_id)


@router.patch("/datasets/{dataset_id}", response_model=DatasetResponse)
def update_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: DatasetUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetResponse:
    return _resource_service.update_dataset(db, current_user, workspace_id, dataset_id, payload)


@router.delete("/datasets/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> None:
    _resource_service.delete_dataset(db, current_user, workspace_id, dataset_id, settings=settings)


@router.post("/datasets/{dataset_id}/archive", response_model=DatasetResponse)
def archive_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetResponse:
    return _resource_service.archive_dataset(db, current_user, workspace_id, dataset_id)


@router.post("/datasets/{dataset_id}/restore", response_model=DatasetResponse)
def restore_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetResponse:
    return _resource_service.restore_dataset(db, current_user, workspace_id, dataset_id)


@router.get("/datasets/{dataset_id}/preview")
def get_dataset_preview(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    return _resource_service.get_dataset_preview(db, current_user, workspace_id, dataset_id)


@router.get("/datasets/{dataset_id}/schema")
def get_dataset_schema(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    return _resource_service.get_dataset_schema(db, current_user, workspace_id, dataset_id)
