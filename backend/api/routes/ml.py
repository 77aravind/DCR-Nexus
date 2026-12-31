"""Stage 5 ML & Predictive Analytics routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy.orm import Session

from backend.api.dependencies import get_current_user, get_settings
from backend.core.config import BackendSettings
from backend.db.models import User
from backend.db.session import get_db, set_rls_tenant_context
from backend.schemas.ml import (
    AnomalyDetectRequest,
    AnomalyDetectResponse,
    ClassifyRequest,
    ClassifyResponse,
    ForecastRequest,
    ForecastResponse,
    ModelStatusResponse,
    RetrainRequest,
    SegmentRequest,
    SegmentResponse,
    TrainingRunResponse,
)
from backend.services.ml_service import MLService, _to_training_run_response
from backend.workers.tasks import (
    retrain_workspace_anomaly_task,
    retrain_workspace_classification_task,
    retrain_workspace_clustering_task,
    retrain_workspace_forecast_task,
)

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["ML & Predictive Analytics"])
_ml_service = MLService()


@router.get("/ml/forecast/model-status", response_model=ModelStatusResponse)
def get_forecast_model_status(
    workspace_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> ModelStatusResponse:
    return _ml_service.get_model_status(db, current_user, workspace_id, settings)


@router.get("/ml/anomaly/model-status", response_model=ModelStatusResponse)
def get_anomaly_model_status(
    workspace_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> ModelStatusResponse:
    return _ml_service.get_anomaly_model_status(db, current_user, workspace_id, settings)


@router.get("/ml/classification/model-status", response_model=ModelStatusResponse)
def get_classification_model_status(
    workspace_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> ModelStatusResponse:
    return _ml_service.get_classification_model_status(db, current_user, workspace_id, settings)


@router.post("/datasets/{dataset_id}/forecast", response_model=ForecastResponse)
def forecast_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: ForecastRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> ForecastResponse:
    return _ml_service.forecast_dataset(db, current_user, workspace_id, dataset_id, payload, settings)


@router.post("/datasets/{dataset_id}/anomaly-detect", response_model=AnomalyDetectResponse)
def detect_dataset_anomalies(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: AnomalyDetectRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> AnomalyDetectResponse:
    return _ml_service.detect_anomalies(db, current_user, workspace_id, dataset_id, payload, settings)


@router.post("/datasets/{dataset_id}/classify", response_model=ClassifyResponse)
def classify_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: ClassifyRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> ClassifyResponse:
    return _ml_service.classify_dataset(db, current_user, workspace_id, dataset_id, payload, settings)


@router.get("/ml/clustering/model-status", response_model=ModelStatusResponse)
def get_clustering_model_status(
    workspace_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> ModelStatusResponse:
    return _ml_service.get_clustering_model_status(db, current_user, workspace_id, settings)


@router.post("/datasets/{dataset_id}/segment", response_model=SegmentResponse)
def segment_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: SegmentRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> SegmentResponse:
    return _ml_service.segment_dataset(db, current_user, workspace_id, dataset_id, payload, settings)


@router.post(
    "/datasets/{dataset_id}/ml/retrain",
    response_model=TrainingRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retrain_workspace_model(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: RetrainRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: BackendSettings = Depends(get_settings),
) -> TrainingRunResponse:
    run = _ml_service.create_training_run(db, current_user, workspace_id, dataset_id, payload)
    if payload.task == "anomaly":
        task_fn = retrain_workspace_anomaly_task
    elif payload.task == "classification":
        task_fn = retrain_workspace_classification_task
    elif payload.task == "clustering":
        task_fn = retrain_workspace_clustering_task
    else:
        task_fn = retrain_workspace_forecast_task

    args = (
        str(run.id),
        str(run.organization_id),
        str(workspace_id),
        str(dataset_id),
    )
    if settings.celery_task_always_eager:
        from backend.workers.celery_app import celery_app

        celery_app.conf.task_always_eager = True
        try:
            task_fn.delay(*args)
        except Exception:
            # Eager task already recorded status="failed" and error_message on MLTrainingRun
            pass
    else:
        dispatched_to_worker = False
        try:
            from backend.workers.celery_app import celery_app

            if celery_app.control.ping(timeout=0.2):
                task_fn.delay(*args)
                dispatched_to_worker = True
        except Exception:
            dispatched_to_worker = False
        if not dispatched_to_worker:
            background_tasks.add_task(task_fn, *args)
    set_rls_tenant_context(db, run.organization_id)
    db.expire_all()
    db.refresh(run)
    return _to_training_run_response(run)


@router.get("/ml/training-runs/{run_id}", response_model=TrainingRunResponse)
def get_training_run(
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TrainingRunResponse:
    return _ml_service.get_training_run(db, current_user, workspace_id, run_id)


@router.get("/datasets/{dataset_id}/ml/latest")
def get_latest_ml_state(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    task: str = "forecast",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    return _ml_service.get_latest_ml_state(db, current_user, workspace_id, dataset_id, task)
