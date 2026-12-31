"""Tenant-aware Document and Dataset metadata service."""

from __future__ import annotations

import uuid
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import BackendSettings
from backend.core.errors import DocumentNotFoundError
from backend.db.models import AuditLog, Dataset, Document, User
from backend.schemas.resources import (
    DatasetRegisterRequest,
    DatasetResponse,
    DatasetUpdateRequest,
    DocumentRegisterRequest,
    DocumentResponse,
    DocumentUpdateRequest,
)
from backend.services.rbac_service import authorize_workspace
from backend.services.storage_service import get_object_storage
from backend.services.tenant_dcr_registry import TenantDCRRegistry


def _to_doc_response(doc: Document) -> DocumentResponse:
    return DocumentResponse(
        id=doc.id,
        organization_id=doc.organization_id,
        workspace_id=doc.workspace_id,
        uploaded_by=doc.uploaded_by,
        dcr_doc_id=doc.dcr_doc_id,
        title=doc.title,
        source_type=doc.source_type,
        source_uri=doc.source_uri,
        content_hash=doc.content_hash,
        status=doc.status,
        metadata=dict(doc.metadata_json or {}),
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _to_ds_response(ds: Dataset) -> DatasetResponse:
    return DatasetResponse(
        id=ds.id,
        organization_id=ds.organization_id,
        workspace_id=ds.workspace_id,
        uploaded_by=ds.uploaded_by,
        name=ds.name,
        source_type=ds.source_type,
        storage_ref=ds.storage_ref,
        row_count=ds.row_count,
        schema_info=dict(ds.schema_json or {}),
        status=ds.status,
        metadata=dict(ds.metadata_json or {}),
        created_at=ds.created_at,
        updated_at=ds.updated_at,
    )


def _audit(
    db: Session,
    *,
    actor: User,
    org_id: uuid.UUID,
    ws_id: uuid.UUID,
    action: str,
    resource_type: str,
    resource_id: str,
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
            metadata_json={},
        )
    )


class ResourceService:
    """Tenant-scoped metadata CRUD for documents and datasets."""

    # ---------------- Documents ---------------- #

    def register_document(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        payload: DocumentRegisterRequest,
    ) -> DocumentResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="documents:write"
        )
        doc_uuid = uuid.uuid4()
        doc = Document(
            id=doc_uuid,
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            uploaded_by=actor.id,
            dcr_doc_id=payload.dcr_doc_id or str(doc_uuid),
            title=payload.title.strip(),
            source_type=payload.source_type,
            source_uri=payload.source_uri,
            content_hash=payload.content_hash,
            status="active",
            metadata_json=dict(payload.metadata),
        )
        db.add(doc)
        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="document.register",
            resource_type="document",
            resource_id=str(doc.id),
        )
        db.flush()
        return _to_doc_response(doc)

    def list_documents(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        include_archived: bool = False,
    ) -> List[DocumentResponse]:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="documents:read"
        )
        stmt = select(Document).where(
            Document.organization_id == ctx.organization.id,
            Document.workspace_id == workspace_id,
            Document.status != "deleted",
        )
        if not include_archived:
            stmt = stmt.where(Document.status == "active")
        docs = db.execute(stmt.order_by(Document.created_at.desc())).scalars().all()
        return [_to_doc_response(d) for d in docs]

    def get_document(
        self, db: Session, actor: User, workspace_id: uuid.UUID, document_id: uuid.UUID
    ) -> DocumentResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="documents:read"
        )
        doc = db.execute(
            select(Document).where(
                Document.id == document_id,
                Document.organization_id == ctx.organization.id,
                Document.workspace_id == workspace_id,
                Document.status != "deleted",
            )
        ).scalar_one_or_none()
        if doc is None:
            raise DocumentNotFoundError("Document not found in this workspace.")
        return _to_doc_response(doc)

    def update_document(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        document_id: uuid.UUID,
        payload: DocumentUpdateRequest,
    ) -> DocumentResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="documents:write"
        )
        doc = db.execute(
            select(Document).where(
                Document.id == document_id,
                Document.organization_id == ctx.organization.id,
                Document.workspace_id == workspace_id,
                Document.status != "deleted",
            )
        ).scalar_one_or_none()
        if doc is None:
            raise DocumentNotFoundError("Document not found in this workspace.")

        if payload.title is not None:
            doc.title = payload.title.strip()
        if payload.status is not None:
            doc.status = payload.status
        if payload.metadata is not None:
            doc.metadata_json = dict(payload.metadata)

        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="document.update",
            resource_type="document",
            resource_id=str(doc.id),
        )
        db.flush()
        return _to_doc_response(doc)

    def delete_document(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        document_id: uuid.UUID,
        *,
        registry: Optional[TenantDCRRegistry] = None,
        settings: Optional[BackendSettings] = None,
    ) -> None:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="documents:delete"
        )
        doc = db.execute(
            select(Document).where(
                Document.id == document_id,
                Document.organization_id == ctx.organization.id,
                Document.workspace_id == workspace_id,
                Document.status != "deleted",
            )
        ).scalar_one_or_none()
        if doc is None:
            raise DocumentNotFoundError("Document not found in this workspace.")

        doc.status = "deleted"
        if registry is not None:
            dcr_svc = registry.get_service(ctx.organization.id, workspace_id)
            pipeline = dcr_svc.ingestion_pipeline
            removed = pipeline.store.delete_by_doc_id(doc.dcr_doc_id)
            if removed > 0:
                pipeline._refresh_bm25()
                pipeline.refresh_dense()

        if doc.storage_key or doc.extracted_text_key:
            storage = get_object_storage(settings)
            for key in (doc.storage_key, doc.extracted_text_key):
                if key:
                    try:
                        storage.delete_object(key)
                    except Exception:
                        pass

        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="document.delete",
            resource_type="document",
            resource_id=str(doc.id),
        )

    def archive_document(
        self, db: Session, actor: User, workspace_id: uuid.UUID, document_id: uuid.UUID
    ) -> DocumentResponse:
        return self.update_document(
            db, actor, workspace_id, document_id, DocumentUpdateRequest(status="archived")
        )

    def restore_document(
        self, db: Session, actor: User, workspace_id: uuid.UUID, document_id: uuid.UUID
    ) -> DocumentResponse:
        return self.update_document(
            db, actor, workspace_id, document_id, DocumentUpdateRequest(status="active")
        )

    def get_document_download_url(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        document_id: uuid.UUID,
        *,
        settings: Optional[BackendSettings] = None,
    ) -> dict:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="documents:read"
        )
        doc = db.execute(
            select(Document).where(
                Document.id == document_id,
                Document.organization_id == ctx.organization.id,
                Document.workspace_id == workspace_id,
                Document.status != "deleted",
            )
        ).scalar_one_or_none()
        if doc is None:
            raise DocumentNotFoundError("Document not found in this workspace.")
        if not doc.storage_key:
            raise DocumentNotFoundError("Document has no stored file.")
        storage = get_object_storage(settings)
        return {
            "document_id": str(doc.id),
            "filename": doc.original_filename or doc.title,
            "download_url": storage.generate_presigned_url(doc.storage_key),
        }

    def get_document_content(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        document_id: uuid.UUID,
        *,
        settings: Optional[BackendSettings] = None,
    ) -> tuple[bytes, str, str]:
        import mimetypes

        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="documents:read"
        )
        doc = db.execute(
            select(Document).where(
                Document.id == document_id,
                Document.organization_id == ctx.organization.id,
                Document.workspace_id == workspace_id,
                Document.status != "deleted",
            )
        ).scalar_one_or_none()
        if doc is None:
            raise DocumentNotFoundError("Document not found in this workspace.")
        if not doc.storage_key:
            raise DocumentNotFoundError("Document has no stored file.")
        storage = get_object_storage(settings)
        raw_bytes = storage.get_bytes(doc.storage_key)
        filename = doc.original_filename or doc.title or "document"
        media_type, _ = mimetypes.guess_type(filename)
        if not media_type:
            media_type = "application/pdf" if str(doc.source_type or "").lower() == "pdf" else "application/octet-stream"
        return raw_bytes, filename, media_type

    # ---------------- Datasets ---------------- #

    def register_dataset(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        payload: DatasetRegisterRequest,
    ) -> DatasetResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:write"
        )
        ds = Dataset(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            uploaded_by=actor.id,
            name=payload.name.strip(),
            source_type=payload.source_type,
            storage_ref=payload.storage_ref,
            row_count=payload.row_count,
            schema_json=dict(payload.schema_info),
            status="active",
            metadata_json=dict(payload.metadata),
        )
        db.add(ds)
        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="dataset.register",
            resource_type="dataset",
            resource_id=str(ds.id),
        )
        db.flush()
        return _to_ds_response(ds)

    def list_datasets(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        include_archived: bool = False,
    ) -> List[DatasetResponse]:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        stmt = select(Dataset).where(
            Dataset.organization_id == ctx.organization.id,
            Dataset.workspace_id == workspace_id,
            Dataset.status != "deleted",
        )
        if not include_archived:
            stmt = stmt.where(Dataset.status == "active")
        datasets = db.execute(stmt.order_by(Dataset.created_at.desc())).scalars().all()
        return [_to_ds_response(d) for d in datasets]

    def get_dataset(
        self, db: Session, actor: User, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> DatasetResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status != "deleted",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Dataset not found in this workspace.")
        return _to_ds_response(ds)

    def update_dataset(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: DatasetUpdateRequest,
    ) -> DatasetResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:write"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status != "deleted",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Dataset not found in this workspace.")

        if payload.name is not None:
            ds.name = payload.name.strip()
        if payload.row_count is not None:
            ds.row_count = payload.row_count
        if payload.schema_info is not None:
            ds.schema_json = dict(payload.schema_info)
        if payload.status is not None:
            ds.status = payload.status
        if payload.metadata is not None:
            ds.metadata_json = dict(payload.metadata)

        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="dataset.update",
            resource_type="dataset",
            resource_id=str(ds.id),
        )
        db.flush()
        return _to_ds_response(ds)

    def delete_dataset(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        *,
        settings: Optional[BackendSettings] = None,
    ) -> None:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:delete"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status != "deleted",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Dataset not found in this workspace.")

        ds.status = "deleted"
        if ds.storage_key or ds.normalized_storage_key:
            storage = get_object_storage(settings)
            for key in (ds.storage_key, ds.normalized_storage_key):
                if key:
                    try:
                        storage.delete_object(key)
                    except Exception:
                        pass

        _audit(
            db,
            actor=actor,
            org_id=ctx.organization.id,
            ws_id=workspace_id,
            action="dataset.delete",
            resource_type="dataset",
            resource_id=str(ds.id),
        )

    def archive_dataset(
        self, db: Session, actor: User, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> DatasetResponse:
        return self.update_dataset(
            db, actor, workspace_id, dataset_id, DatasetUpdateRequest(status="archived")
        )

    def restore_dataset(
        self, db: Session, actor: User, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> DatasetResponse:
        return self.update_dataset(
            db, actor, workspace_id, dataset_id, DatasetUpdateRequest(status="active")
        )

    def get_dataset_preview(
        self, db: Session, actor: User, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> dict:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status != "deleted",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Dataset not found in this workspace.")
        return {
            "dataset_id": str(ds.id),
            "processing_status": ds.processing_status,
            "preview": dict(ds.preview_json or {}),
        }

    def get_dataset_schema(
        self, db: Session, actor: User, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> dict:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status != "deleted",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Dataset not found in this workspace.")
        return {
            "dataset_id": str(ds.id),
            "processing_status": ds.processing_status,
            "row_count": ds.row_count,
            "column_count": ds.column_count,
            "schema": dict(ds.schema_json or {}),
            "cleaning_summary": dict(ds.cleaning_summary_json or {}),
        }
