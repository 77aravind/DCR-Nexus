"""Ingestion endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from backend.api.dependencies import get_dcr_service
from backend.schemas.common import ErrorResponse
from backend.schemas.ingestion import IngestionJobResponse, IngestionRequest
from backend.services.dcr_service import DCRService

router = APIRouter(prefix="/api/v1/ingestion", tags=["Ingestion"])


@router.post(
    "",
    response_model=IngestionJobResponse,
    status_code=status.HTTP_201_CREATED,
    responses={400: {"model": ErrorResponse}, 422: {"model": ErrorResponse}, 502: {"model": ErrorResponse}},
    summary="Ingest documents or gateway query into DCR indices",
)
def ingest_data(
    payload: IngestionRequest,
    service: DCRService = Depends(get_dcr_service),
) -> IngestionJobResponse:
    return service.ingest(payload)


@router.get(
    "/{job_id}",
    response_model=IngestionJobResponse,
    responses={404: {"model": ErrorResponse}},
    summary="Get ingestion job status by job_id",
)
def get_ingestion_job(
    job_id: str,
    service: DCRService = Depends(get_dcr_service),
) -> IngestionJobResponse:
    return service.get_ingestion_job(job_id)

