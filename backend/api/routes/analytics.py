"""Stage 4 Business Intelligence (BI) analytics routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user, get_settings
from backend.core.config import BackendSettings
from backend.db.models import User
from backend.db.session import get_db
from backend.schemas.analytics import (
    AggregationRequest,
    AggregationResponse,
    CorrelationRequest,
    CorrelationResponse,
    DatasetQuestionRequest,
    DatasetQuestionResponse,
    DescriptiveStatsResponse,
    KPIRequest,
    KPIResponse,
    TrendRequest,
    TrendResponse,
)
from backend.services.bi_analytics_service import BIAnalyticsService

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/datasets/{dataset_id}/analytics",
    tags=["BI Analytics"],
)
_bi_service = BIAnalyticsService()


@router.post("/kpis", response_model=KPIResponse)
def compute_kpis(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: KPIRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> KPIResponse:
    return _bi_service.compute_kpis(db, current_user, workspace_id, dataset_id, payload, settings)


@router.get("/summary", response_model=DescriptiveStatsResponse)
def get_descriptive_summary(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> DescriptiveStatsResponse:
    return _bi_service.compute_descriptive_stats(db, current_user, workspace_id, dataset_id, settings)


@router.post("/trend", response_model=TrendResponse)
def compute_trend(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: TrendRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> TrendResponse:
    return _bi_service.compute_trend(db, current_user, workspace_id, dataset_id, payload, settings)


@router.post("/aggregate", response_model=AggregationResponse)
def compute_aggregation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: AggregationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> AggregationResponse:
    return _bi_service.compute_aggregation(db, current_user, workspace_id, dataset_id, payload, settings)


@router.post("/correlations", response_model=CorrelationResponse)
def compute_correlations(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: CorrelationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> CorrelationResponse:
    return _bi_service.compute_correlation(db, current_user, workspace_id, dataset_id, payload, settings)


@router.post("/ask", response_model=DatasetQuestionResponse)
def ask_dataset_question(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: DatasetQuestionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> DatasetQuestionResponse:
    return _bi_service.answer_dataset_question(
        db, current_user, workspace_id, dataset_id, payload.question, settings
    )
