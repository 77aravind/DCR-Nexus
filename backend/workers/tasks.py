"""Celery background tasks for dataset and document ingestion."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from backend.api.dependencies import get_default_tenant_registry
from backend.db.models import AuditLog, Dataset, Document, IngestionJob, UsageRecord
from backend.db.session import get_session_factory, set_rls_tenant_context
from backend.schemas.ingestion import DocumentInput, IngestionRequest
from backend.services.dataset_ingestion_service import parse_and_clean_dataset
from backend.services.document_ingestion_service import extract_document_content
from backend.services.storage_service import build_tenant_object_key, get_object_storage
from backend.workers.celery_app import celery_app


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def run_dataset_ingestion_job(
    *,
    job_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
    sheet_name: Optional[str] = None,
) -> dict:
    """Idempotent dataset processing pipeline (callable directly or via Celery)."""
    org_uuid = uuid.UUID(organization_id)
    ws_uuid = uuid.UUID(workspace_id)
    ds_uuid = uuid.UUID(dataset_id)
    job_uuid = uuid.UUID(job_id)

    factory = get_session_factory()
    storage = get_object_storage()

    with factory() as db:
        set_rls_tenant_context(db, org_uuid)
        job = db.execute(
            select(IngestionJob).where(IngestionJob.id == job_uuid)
        ).scalar_one_or_none()
        ds = db.execute(
            select(Dataset).where(Dataset.id == ds_uuid)
        ).scalar_one_or_none()

        if job is None or ds is None:
            return {"status": "missing"}
        if job.status == "completed":
            return {"status": "already_completed"}

        job.status = "processing"
        job.stage = "parsing"
        job.progress_pct = 20
        job.attempts += 1
        job.started_at = job.started_at or _utc_now()
        ds.processing_status = "processing"
        db.commit()

    try:
        raw_bytes = storage.get_bytes(ds.storage_key or "")
        ext = "." + (ds.original_filename or "data.csv").rsplit(".", 1)[-1].lower()
        processed = parse_and_clean_dataset(raw_bytes, extension=ext, sheet_name=sheet_name)

        norm_key = build_tenant_object_key(
            organization_id=org_uuid,
            workspace_id=ws_uuid,
            kind="datasets/normalized",
            resource_id=ds_uuid,
            filename="normalized.csv",
        )
        storage.put_bytes(norm_key, processed.normalized_csv_bytes, content_type="text/csv")

        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            job = db.execute(select(IngestionJob).where(IngestionJob.id == job_uuid)).scalar_one()
            ds = db.execute(select(Dataset).where(Dataset.id == ds_uuid)).scalar_one()

            ds.normalized_storage_key = norm_key
            ds.row_count = processed.row_count
            ds.column_count = processed.column_count
            ds.schema_json = processed.schema_json
            ds.preview_json = processed.preview_json
            ds.cleaning_summary_json = processed.cleaning_summary_json
            ds.metadata_json = {**(ds.metadata_json or {}), **processed.metadata_updates}
            ds.processing_status = "completed"

            job.status = "completed"
            job.stage = "completed"
            job.progress_pct = 100
            job.completed_at = _utc_now()

            db.add(
                AuditLog(
                    actor_user_id=ds.uploaded_by,
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    action="dataset.ingest.completed",
                    resource_type="dataset",
                    resource_id=str(ds_uuid),
                    outcome="success",
                    metadata_json={"row_count": processed.row_count, "column_count": processed.column_count},
                )
            )
            db.commit()

        return {"status": "completed", "dataset_id": dataset_id}
    except Exception as exc:
        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            job = db.execute(select(IngestionJob).where(IngestionJob.id == job_uuid)).scalar_one_or_none()
            ds = db.execute(select(Dataset).where(Dataset.id == ds_uuid)).scalar_one_or_none()
            if job is not None:
                job.status = "failed"
                job.stage = "failed"
                job.error_message = str(exc)[:1000]
                job.completed_at = _utc_now()
            if ds is not None:
                ds.processing_status = "failed"
            db.commit()
        raise


@celery_app.task(name="dcr_nexus.process_dataset_upload")
def process_dataset_upload_task(
    job_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
    sheet_name: Optional[str] = None,
) -> dict:
    return run_dataset_ingestion_job(
        job_id=job_id,
        organization_id=organization_id,
        workspace_id=workspace_id,
        dataset_id=dataset_id,
        sheet_name=sheet_name,
    )


def run_document_ingestion_job(
    *,
    job_id: str,
    organization_id: str,
    workspace_id: str,
    document_id: str,
    sync_dense: bool = True,
) -> dict:
    """Idempotent document extraction, chunking, and DCR indexing pipeline."""
    org_uuid = uuid.UUID(organization_id)
    ws_uuid = uuid.UUID(workspace_id)
    doc_uuid = uuid.UUID(document_id)
    job_uuid = uuid.UUID(job_id)

    factory = get_session_factory()
    storage = get_object_storage()

    with factory() as db:
        set_rls_tenant_context(db, org_uuid)
        job = db.execute(select(IngestionJob).where(IngestionJob.id == job_uuid)).scalar_one_or_none()
        doc = db.execute(select(Document).where(Document.id == doc_uuid)).scalar_one_or_none()

        if job is None or doc is None:
            return {"status": "missing"}
        if job.status == "completed":
            return {"status": "already_completed"}

        job.status = "processing"
        job.stage = "extracting"
        job.progress_pct = 20
        job.attempts += 1
        job.started_at = job.started_at or _utc_now()
        doc.processing_status = "processing"
        db.commit()

    try:
        raw_bytes = storage.get_bytes(doc.storage_key or "")
        ext = "." + (doc.original_filename or "doc.txt").rsplit(".", 1)[-1].lower()
        extracted = extract_document_content(raw_bytes, extension=ext)

        extracted_key = build_tenant_object_key(
            organization_id=org_uuid,
            workspace_id=ws_uuid,
            kind="documents/extracted",
            resource_id=doc_uuid,
            filename="extracted.json",
        )
        storage.put_bytes(extracted_key, extracted.extracted_json_bytes, content_type="application/json")

        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            job = db.execute(select(IngestionJob).where(IngestionJob.id == job_uuid)).scalar_one()
            job.stage = "indexing"
            job.progress_pct = 60
            db.commit()

        registry = get_default_tenant_registry()
        dcr_service = registry.get_service(org_uuid, ws_uuid)
        ing_res = dcr_service.ingest(
            IngestionRequest(
                documents=[
                    DocumentInput(
                        doc_id=doc.dcr_doc_id,
                        title=doc.title,
                        content=extracted.text,
                        source=doc.source_type,
                        metadata={
                            "document_id": str(doc.id),
                            "page_count": extracted.page_count,
                            "table_count": extracted.table_count,
                        },
                    )
                ],
                sync_dense=sync_dense,
            ),
            tenant_metadata={"organization_id": organization_id, "workspace_id": workspace_id},
        )

        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            job = db.execute(select(IngestionJob).where(IngestionJob.id == job_uuid)).scalar_one()
            doc = db.execute(select(Document).where(Document.id == doc_uuid)).scalar_one()

            doc.extracted_text_key = extracted_key
            doc.page_count = extracted.page_count
            doc.chunk_count = ing_res.chunks_produced
            doc.metadata_json = {
                **(doc.metadata_json or {}),
                **extracted.metadata,
                "table_count": extracted.table_count,
            }
            doc.processing_status = "completed"

            job.status = "completed"
            job.stage = "completed"
            job.progress_pct = 100
            job.completed_at = _utc_now()

            db.add(
                AuditLog(
                    actor_user_id=doc.uploaded_by,
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    action="document.ingest.completed",
                    resource_type="document",
                    resource_id=str(doc_uuid),
                    outcome="success",
                    metadata_json={"chunks_produced": ing_res.chunks_produced, "page_count": extracted.page_count},
                )
            )
            db.add(
                UsageRecord(
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    user_id=doc.uploaded_by,
                    event_type="ingestion",
                    latency_ms=sum(ing_res.latency_ms.values()) if ing_res.latency_ms else None,
                    metadata_json={"chunks_produced": ing_res.chunks_produced, "source_type": doc.source_type},
                )
            )
            db.commit()

        return {"status": "completed", "document_id": document_id, "chunks_produced": ing_res.chunks_produced}
    except Exception as exc:
        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            job = db.execute(select(IngestionJob).where(IngestionJob.id == job_uuid)).scalar_one_or_none()
            doc = db.execute(select(Document).where(Document.id == doc_uuid)).scalar_one_or_none()
            if job is not None:
                job.status = "failed"
                job.stage = "failed"
                job.error_message = str(exc)[:1000]
                job.completed_at = _utc_now()
            if doc is not None:
                doc.processing_status = "failed"
            db.commit()
        raise


@celery_app.task(name="dcr_nexus.process_document_upload")
def process_document_upload_task(
    job_id: str,
    organization_id: str,
    workspace_id: str,
    document_id: str,
    sync_dense: bool = True,
) -> dict:
    return run_document_ingestion_job(
        job_id=job_id,
        organization_id=organization_id,
        workspace_id=workspace_id,
        document_id=document_id,
        sync_dense=sync_dense,
    )


@celery_app.task(name="dcr_nexus.retrain_workspace_forecast")
def retrain_workspace_forecast_task(
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    from backend.services.ml_service import execute_workspace_retraining_job

    return execute_workspace_retraining_job(
        run_id=run_id,
        organization_id=organization_id,
        workspace_id=workspace_id,
        dataset_id=dataset_id,
    )


@celery_app.task(name="dcr_nexus.retrain_workspace_anomaly")
def retrain_workspace_anomaly_task(
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    from backend.services.ml_service import execute_workspace_anomaly_retraining_job

    return execute_workspace_anomaly_retraining_job(
        run_id=run_id,
        organization_id=organization_id,
        workspace_id=workspace_id,
        dataset_id=dataset_id,
    )


@celery_app.task(name="dcr_nexus.retrain_workspace_classification")
def retrain_workspace_classification_task(
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    from backend.services.ml_service import execute_workspace_classification_retraining_job

    return execute_workspace_classification_retraining_job(
        run_id=run_id,
        organization_id=organization_id,
        workspace_id=workspace_id,
        dataset_id=dataset_id,
    )


@celery_app.task(name="dcr_nexus.retrain_workspace_clustering")
def retrain_workspace_clustering_task(
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    from backend.services.ml_service import execute_workspace_clustering_retraining_job

    return execute_workspace_clustering_retraining_job(
        run_id=run_id,
        organization_id=organization_id,
        workspace_id=workspace_id,
        dataset_id=dataset_id,
    )
