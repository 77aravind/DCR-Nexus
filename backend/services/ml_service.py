"""Stage 5 ML Service: base/workspace model routing, MLflow tracking, forecasting, and retraining."""

from __future__ import annotations

import io
import json
import logging
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import joblib
import pandas as pd
import xgboost  # noqa: F401 - initialize XGBoost native runtime on main thread
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import BackendSettings, get_backend_settings
from backend.core.errors import DocumentNotFoundError, InvalidInputError
from backend.db.models import (
    AuditLog,
    Dataset,
    MLModelRecord,
    MLPredictionRecord,
    MLTrainingRun,
    UsageRecord,
    User,
)
from backend.db.session import get_session_factory, set_rls_tenant_context
from backend.schemas.ml import (
    AnomalyDetectRequest,
    AnomalyDetectResponse,
    AnomalyRecordItem,
    ClassificationRecordItem,
    ClassifyRequest,
    ClassifyResponse,
    ClusterAssignmentItem,
    ClusterSummaryItem,
    ForecastPoint,
    ForecastRequest,
    ForecastResponse,
    ModelStatusResponse,
    RetrainRequest,
    SegmentRequest,
    SegmentResponse,
    TrainingRunResponse,
)
from backend.services.anomaly_pipeline import (
    normalize_anomaly_dataframe,
    score_with_model,
    train_workspace_anomaly_model,
)
from backend.services.classification_pipeline import (
    normalize_classification_dataframe,
    score_with_classifier,
    train_workspace_classifier,
)
from backend.services.clustering_pipeline import (
    assign_clusters,
    normalize_clustering_dataframe,
    train_workspace_cluster_model,
)
from backend.services.forecast_pipeline import (
    FEATURE_COLS,
    forecast_horizon,
    normalize_forecast_dataframe,
    train_workspace_forecast_model,
)
from backend.services.rbac_service import authorize_workspace
from backend.services.storage_service import get_object_storage

logger = logging.getLogger("dcr_nexus.ml")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


_BASE_MODEL_CACHE: Dict[str, tuple[Any, Dict[str, Any], Path]] = {}


def _json_safe(val: Any) -> Any:
    """Recursively convert numpy scalars and NaN/Inf floats into strict JSON-safe Python types."""
    import math
    import numpy as np

    if isinstance(val, dict):
        return {str(k): _json_safe(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_json_safe(v) for v in val]
    if isinstance(val, (np.integer,)):
        return int(val)
    if isinstance(val, (np.floating, float)):
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(val, (np.bool_,)):
        return bool(val)
    return val


def _ensure_sklearn_pickle_compat() -> None:
    """Provide compatibility shims for artifacts pickled on scikit-learn 1.6.x."""
    try:
        import sklearn._loss._loss as loss_mod
        import sklearn.compose._column_transformer as ct

        sys.modules.setdefault("_loss", loss_mod)
        if not hasattr(ct, "_RemainderColsList"):
            class _RemainderColsList(list):
                pass

            ct._RemainderColsList = _RemainderColsList  # type: ignore[attr-defined]
    except Exception:
        pass


def _patch_loaded_sklearn_model(obj: Any) -> None:
    """Patch scikit-learn 1.6.x attributes on loaded estimators for 1.9.x runtime."""
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import Pipeline

    if isinstance(obj, SimpleImputer):
        if not hasattr(obj, "_fill_dtype"):
            obj._fill_dtype = getattr(obj, "_fit_dtype", object)
    elif isinstance(obj, Pipeline):
        for _, step in obj.steps:
            _patch_loaded_sklearn_model(step)
    elif isinstance(obj, ColumnTransformer):
        for _, trans, _ in obj.transformers_:
            _patch_loaded_sklearn_model(trans)


def _load_base_artifact(settings: BackendSettings, task: str = "forecasting") -> tuple[Any, Dict[str, Any], Path]:
    if task == "anomaly":
        base_dir = Path(settings.ml_anomaly_base_artifact_dir)
    elif task == "classification":
        base_dir = Path(settings.ml_classification_base_artifact_dir)
    elif task == "clustering":
        base_dir = Path(settings.ml_clustering_base_artifact_dir)
    else:
        base_dir = Path(settings.ml_base_artifact_dir)
    cache_key = f"{task}:{base_dir.resolve()}"
    if cache_key in _BASE_MODEL_CACHE:
        return _BASE_MODEL_CACHE[cache_key]

    model_path = base_dir / "model.joblib"
    meta_path = base_dir / "metadata.json"
    if not model_path.exists() or not meta_path.exists():
        raise DocumentNotFoundError(
            f"Base {task} artifact not found at '{base_dir}'."
        )
    _ensure_sklearn_pickle_compat()
    model = joblib.load(model_path)
    _patch_loaded_sklearn_model(model)
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    _BASE_MODEL_CACHE[cache_key] = (model, metadata, model_path)
    return model, metadata, model_path


def _log_to_mlflow(
    *,
    settings: BackendSettings,
    experiment_name: str,
    run_name: str,
    params: Dict[str, Any],
    metrics: Dict[str, float],
    model: Any,
    registered_model_name: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """Log run, metrics, and model artifact to MLflow with safe fallback."""
    try:
        import mlflow
        import mlflow.sklearn

        mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
        mlflow.set_experiment(experiment_name)
        with mlflow.start_run(run_name=run_name) as run:
            mlflow.log_params(params)
            mlflow.log_metrics({k: float(v) for k, v in metrics.items() if isinstance(v, (int, float))})
            mlflow.sklearn.log_model(
                sk_model=model,
                artifact_path="model",
                registered_model_name=registered_model_name,
            )
            run_id = run.info.run_id
            model_uri = f"runs:/{run_id}/model"
            return run_id, model_uri
    except Exception as exc:
        logger.warning("MLflow tracking fallback (%s): %s", exc.__class__.__name__, exc)
        return None, None


class MLService:
    """Manages forecasting inference, model routing, and company-specific retraining."""

    def ensure_base_model_registered(
        self, db: Session, settings: Optional[BackendSettings] = None, task: str = "forecasting"
    ) -> MLModelRecord:
        cfg = settings or get_backend_settings()
        existing = db.execute(
            select(MLModelRecord).where(
                MLModelRecord.model_source == "base",
                MLModelRecord.task == task,
                MLModelRecord.is_active.is_(True),
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        model, meta, model_path = _load_base_artifact(cfg, task=task)
        if task == "anomaly":
            default_name = "dcr_nexus_anomaly_base"
            default_algo = "IsolationForest"
        elif task == "classification":
            default_name = "dcr_nexus_classification_base"
            default_algo = "HistGradientBoostingClassifier"
        elif task == "clustering":
            default_name = "dcr_nexus_clustering_base"
            default_algo = "KMeans"
        else:
            default_name = "dcr_nexus_forecast_base"
            default_algo = "xgboost_regressor"

        metrics_payload = dict(meta.get("metrics") or {})
        for extra_key in ("threshold", "score_direction", "positive_label", "num_cols", "cat_cols", "n_clusters", "cluster_profiles"):
            if extra_key in meta:
                metrics_payload[extra_key] = meta[extra_key]

        run_id, model_uri = _log_to_mlflow(
            settings=cfg,
            experiment_name="dcr_nexus_base_models",
            run_name=meta.get("model_name", default_name),
            params={
                "task": task,
                "algorithm": meta.get("algorithm", default_algo),
            },
            metrics={k: float(v) for k, v in metrics_payload.items() if isinstance(v, (int, float))},
            model=model,
            registered_model_name=meta.get("model_name", default_name),
        )

        rec = MLModelRecord(
            organization_id=None,
            workspace_id=None,
            model_name=meta.get("model_name", default_name),
            task=task,
            algorithm=meta.get("algorithm", default_algo),
            model_source="base",
            version=meta.get("version", "v1"),
            mlflow_run_id=run_id,
            mlflow_model_uri=model_uri,
            artifact_path=str(model_path),
            feature_cols_json=list(meta.get("feature_cols") or FEATURE_COLS),
            metrics_json=metrics_payload,
            is_active=True,
        )
        db.add(rec)
        db.flush()
        return rec

    def _resolve_model(
        self,
        db: Session,
        *,
        org_id: uuid.UUID,
        workspace_id: uuid.UUID,
        prefer_source: str,
        settings: BackendSettings,
        task: str = "forecasting",
    ) -> tuple[Any, MLModelRecord]:
        base_rec = self.ensure_base_model_registered(db, settings, task=task)
        ws_rec = db.execute(
            select(MLModelRecord)
            .where(
                MLModelRecord.organization_id == org_id,
                MLModelRecord.workspace_id == workspace_id,
                MLModelRecord.task == task,
                MLModelRecord.model_source == "workspace",
                MLModelRecord.is_active.is_(True),
            )
            .order_by(MLModelRecord.created_at.desc())
        ).scalar_one_or_none()

        if prefer_source == "workspace":
            if ws_rec is None:
                raise DocumentNotFoundError(f"No active workspace-specific {task} model found.")
            chosen = ws_rec
        elif prefer_source == "base" or ws_rec is None:
            chosen = base_rec
        else:
            chosen = ws_rec

        if chosen.model_source == "base":
            model, _, _ = _load_base_artifact(settings, task=task)
        elif chosen.artifact_path and Path(chosen.artifact_path).exists():
            _ensure_sklearn_pickle_compat()
            model = joblib.load(chosen.artifact_path)
            _patch_loaded_sklearn_model(model)
        else:
            model, _, _ = _load_base_artifact(settings, task=task)
            chosen = base_rec
        return model, chosen

    def get_model_status(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        settings: Optional[BackendSettings] = None,
    ) -> ModelStatusResponse:
        cfg = settings or get_backend_settings()
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        base_rec = self.ensure_base_model_registered(db, cfg)
        ws_rec = db.execute(
            select(MLModelRecord)
            .where(
                MLModelRecord.organization_id == ctx.organization.id,
                MLModelRecord.workspace_id == workspace_id,
                MLModelRecord.task == "forecasting",
                MLModelRecord.model_source == "workspace",
                MLModelRecord.is_active.is_(True),
            )
            .order_by(MLModelRecord.created_at.desc())
        ).scalar_one_or_none()

        active = ws_rec or base_rec
        return ModelStatusResponse(
            workspace_id=workspace_id,
            active_model_source=active.model_source,  # type: ignore[arg-type]
            active_model_name=active.model_name,
            active_model_version=active.version,
            active_metrics=dict(active.metrics_json or {}),
            base_model_name=base_rec.model_name,
            base_model_version=base_rec.version,
            has_workspace_model=ws_rec is not None,
            mlflow_tracking_uri=cfg.mlflow_tracking_uri,
        )

    def forecast_dataset(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: ForecastRequest,
        settings: Optional[BackendSettings] = None,
    ) -> ForecastResponse:
        cfg = settings or get_backend_settings()
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status == "active",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Active dataset not found in this workspace.")
        if ds.processing_status != "completed":
            raise InvalidInputError(f"Dataset is not ready (status='{ds.processing_status}').")

        key = ds.normalized_storage_key or ds.storage_key
        if not key:
            raise InvalidInputError("Dataset has no stored data.")

        storage = get_object_storage(cfg)
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(key)))

        model, model_rec = self._resolve_model(
            db,
            org_id=ctx.organization.id,
            workspace_id=workspace_id,
            prefer_source=payload.prefer_model_source,
            settings=cfg,
        )
        existing_fam_map = (model_rec.metrics_json or {}).get("family_mapping")
        normalized = normalize_forecast_dataframe(
            raw_df,
            column_mapping=payload.column_mapping,
            freq=payload.freq,
            existing_family_mapping=existing_fam_map,
        )
        preds = forecast_horizon(model, normalized, horizon=payload.horizon)

        pred_rec = MLPredictionRecord(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            user_id=actor.id,
            model_name=model_rec.model_name,
            model_source=model_rec.model_source,
            model_version=model_rec.version,
            horizon=payload.horizon,
            predictions_json=preds,
            metrics_json=dict(model_rec.metrics_json or {}),
        )
        db.add(pred_rec)
        db.add(
            UsageRecord(
                organization_id=ctx.organization.id,
                workspace_id=workspace_id,
                user_id=actor.id,
                event_type="ml_forecast",
                model=f"{model_rec.model_name}:{model_rec.version}",
                metadata_json={
                    "dataset_id": str(dataset_id),
                    "model_source": model_rec.model_source,
                    "horizon": payload.horizon,
                },
            )
        )
        db.flush()

        return ForecastResponse(
            prediction_id=pred_rec.id,
            dataset_id=dataset_id,
            model_source=model_rec.model_source,  # type: ignore[arg-type]
            model_name=model_rec.model_name,
            model_version=model_rec.version,
            algorithm=model_rec.algorithm,
            freq=normalized.freq,
            horizon=payload.horizon,
            resolved_columns=normalized.resolved_columns,
            model_metrics={
                k: v for k, v in (model_rec.metrics_json or {}).items() if k != "family_mapping"
            },
            predictions=[ForecastPoint(**p) for p in preds],
        )

    def get_anomaly_model_status(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        settings: Optional[BackendSettings] = None,
    ) -> ModelStatusResponse:
        cfg = settings or get_backend_settings()
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        base_rec = self.ensure_base_model_registered(db, cfg, task="anomaly")
        ws_rec = db.execute(
            select(MLModelRecord)
            .where(
                MLModelRecord.organization_id == ctx.organization.id,
                MLModelRecord.workspace_id == workspace_id,
                MLModelRecord.task == "anomaly",
                MLModelRecord.model_source == "workspace",
                MLModelRecord.is_active.is_(True),
            )
            .order_by(MLModelRecord.created_at.desc())
        ).scalar_one_or_none()

        active = ws_rec or base_rec
        return ModelStatusResponse(
            workspace_id=workspace_id,
            active_model_source=active.model_source,  # type: ignore[arg-type]
            active_model_name=active.model_name,
            active_model_version=active.version,
            active_metrics=dict(active.metrics_json or {}),
            base_model_name=base_rec.model_name,
            base_model_version=base_rec.version,
            has_workspace_model=ws_rec is not None,
            mlflow_tracking_uri=cfg.mlflow_tracking_uri,
        )

    def detect_anomalies(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: AnomalyDetectRequest,
        settings: Optional[BackendSettings] = None,
    ) -> AnomalyDetectResponse:
        cfg = settings or get_backend_settings()
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status == "active",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Active dataset not found in this workspace.")
        if ds.processing_status != "completed":
            raise InvalidInputError(f"Dataset is not ready (status='{ds.processing_status}').")

        key = ds.normalized_storage_key or ds.storage_key
        if not key:
            raise InvalidInputError("Dataset has no stored data.")

        storage = get_object_storage(cfg)
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(key)))

        model, model_rec = self._resolve_model(
            db,
            org_id=ctx.organization.id,
            workspace_id=workspace_id,
            prefer_source=payload.prefer_model_source,
            settings=cfg,
            task="anomaly",
        )
        feature_cols = list(model_rec.feature_cols_json or [])
        threshold = float((model_rec.metrics_json or {}).get("threshold", -0.07967039718054912))
        score_direction = str(
            (model_rec.metrics_json or {}).get("score_direction", "higher_is_more_anomalous")
        )

        normalized = normalize_anomaly_dataframe(
            raw_df,
            feature_cols=feature_cols,
            column_mapping=payload.column_mapping,
        )
        scored = score_with_model(
            model,
            normalized,
            feature_cols=feature_cols,
            threshold=threshold,
            top_k=payload.top_k,
        )

        pred_rec = MLPredictionRecord(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            user_id=actor.id,
            model_name=model_rec.model_name,
            model_source=model_rec.model_source,
            model_version=model_rec.version,
            horizon=scored.total_rows,
            predictions_json=_json_safe(scored.top_anomalies),
            metrics_json=_json_safe(
                {
                    "anomaly_count": scored.anomaly_count,
                    "anomaly_rate": scored.anomaly_rate,
                    "threshold": scored.threshold,
                    "min_score": scored.min_score,
                    "max_score": scored.max_score,
                    "mean_score": scored.mean_score,
                }
            ),
        )
        db.add(pred_rec)
        db.add(
            UsageRecord(
                organization_id=ctx.organization.id,
                workspace_id=workspace_id,
                user_id=actor.id,
                event_type="ml_anomaly",
                model=f"{model_rec.model_name}:{model_rec.version}",
                metadata_json={
                    "dataset_id": str(dataset_id),
                    "model_source": model_rec.model_source,
                    "total_rows": scored.total_rows,
                    "anomaly_count": scored.anomaly_count,
                },
            )
        )
        db.flush()

        return AnomalyDetectResponse(
            prediction_id=pred_rec.id,
            dataset_id=dataset_id,
            model_source=model_rec.model_source,  # type: ignore[arg-type]
            model_name=model_rec.model_name,
            model_version=model_rec.version,
            algorithm=model_rec.algorithm,
            score_direction=score_direction,
            threshold=scored.threshold,
            total_rows=scored.total_rows,
            anomaly_count=scored.anomaly_count,
            anomaly_rate=scored.anomaly_rate,
            min_score=scored.min_score,
            max_score=scored.max_score,
            mean_score=scored.mean_score,
            resolved_columns=normalized.resolved_columns,
            top_anomalies=[AnomalyRecordItem(**r) for r in scored.top_anomalies],
        )

    def get_classification_model_status(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        settings: Optional[BackendSettings] = None,
    ) -> ModelStatusResponse:
        cfg = settings or get_backend_settings()
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        base_rec = self.ensure_base_model_registered(db, cfg, task="classification")
        ws_rec = db.execute(
            select(MLModelRecord)
            .where(
                MLModelRecord.organization_id == ctx.organization.id,
                MLModelRecord.workspace_id == workspace_id,
                MLModelRecord.task == "classification",
                MLModelRecord.model_source == "workspace",
                MLModelRecord.is_active.is_(True),
            )
            .order_by(MLModelRecord.created_at.desc())
        ).scalar_one_or_none()

        active = ws_rec or base_rec
        return ModelStatusResponse(
            workspace_id=workspace_id,
            active_model_source=active.model_source,  # type: ignore[arg-type]
            active_model_name=active.model_name,
            active_model_version=active.version,
            active_metrics=dict(active.metrics_json or {}),
            base_model_name=base_rec.model_name,
            base_model_version=base_rec.version,
            has_workspace_model=ws_rec is not None,
            mlflow_tracking_uri=cfg.mlflow_tracking_uri,
        )

    def classify_dataset(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: ClassifyRequest,
        settings: Optional[BackendSettings] = None,
    ) -> ClassifyResponse:
        cfg = settings or get_backend_settings()
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status == "active",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Active dataset not found in this workspace.")
        if ds.processing_status != "completed":
            raise InvalidInputError(f"Dataset is not ready (status='{ds.processing_status}').")

        key = ds.normalized_storage_key or ds.storage_key
        if not key:
            raise InvalidInputError("Dataset has no stored data.")

        storage = get_object_storage(cfg)
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(key)))

        model, model_rec = self._resolve_model(
            db,
            org_id=ctx.organization.id,
            workspace_id=workspace_id,
            prefer_source=payload.prefer_model_source,
            settings=cfg,
            task="classification",
        )
        meta_json = dict(model_rec.metrics_json or {})
        feature_cols = list(model_rec.feature_cols_json or [])
        num_cols = list(meta_json.get("num_cols") or [])
        cat_cols = list(meta_json.get("cat_cols") or [])
        threshold = float(meta_json.get("threshold", 0.305))
        positive_label = int(meta_json.get("positive_label", 1))

        normalized = normalize_classification_dataframe(
            raw_df,
            feature_cols=feature_cols,
            num_cols=num_cols,
            cat_cols=cat_cols,
            column_mapping=payload.column_mapping,
        )
        scored = score_with_classifier(
            model,
            normalized,
            feature_cols=feature_cols,
            threshold=threshold,
            positive_label=positive_label,
            top_k=payload.top_k,
        )

        pred_rec = MLPredictionRecord(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            user_id=actor.id,
            model_name=model_rec.model_name,
            model_source=model_rec.model_source,
            model_version=model_rec.version,
            horizon=scored.total_rows,
            predictions_json=_json_safe(scored.top_predictions),
            metrics_json=_json_safe(
                {
                    "positive_count": scored.positive_count,
                    "positive_rate": scored.positive_rate,
                    "threshold": scored.threshold,
                }
            ),
        )
        db.add(pred_rec)
        db.add(
            UsageRecord(
                organization_id=ctx.organization.id,
                workspace_id=workspace_id,
                user_id=actor.id,
                event_type="ml_classify",
                model=f"{model_rec.model_name}:{model_rec.version}",
                metadata_json={
                    "dataset_id": str(dataset_id),
                    "model_source": model_rec.model_source,
                    "total_rows": scored.total_rows,
                    "positive_count": scored.positive_count,
                },
            )
        )
        db.flush()

        return ClassifyResponse(
            prediction_id=pred_rec.id,
            dataset_id=dataset_id,
            model_source=model_rec.model_source,  # type: ignore[arg-type]
            model_name=model_rec.model_name,
            model_version=model_rec.version,
            algorithm=model_rec.algorithm,
            threshold=scored.threshold,
            positive_label=scored.positive_label,
            total_rows=scored.total_rows,
            positive_count=scored.positive_count,
            positive_rate=scored.positive_rate,
            mean_probability=scored.mean_probability,
            max_probability=scored.max_probability,
            resolved_columns=normalized.resolved_columns,
            top_predictions=[ClassificationRecordItem(**r) for r in scored.top_predictions],
        )

    def get_clustering_model_status(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        settings: Optional[BackendSettings] = None,
    ) -> ModelStatusResponse:
        cfg = settings or get_backend_settings()
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        base_rec = self.ensure_base_model_registered(db, cfg, task="clustering")
        ws_rec = db.execute(
            select(MLModelRecord)
            .where(
                MLModelRecord.organization_id == ctx.organization.id,
                MLModelRecord.workspace_id == workspace_id,
                MLModelRecord.task == "clustering",
                MLModelRecord.model_source == "workspace",
                MLModelRecord.is_active.is_(True),
            )
            .order_by(MLModelRecord.created_at.desc())
        ).scalar_one_or_none()

        active = ws_rec or base_rec
        return ModelStatusResponse(
            workspace_id=workspace_id,
            active_model_source=active.model_source,  # type: ignore[arg-type]
            active_model_name=active.model_name,
            active_model_version=active.version,
            active_metrics=dict(active.metrics_json or {}),
            base_model_name=base_rec.model_name,
            base_model_version=base_rec.version,
            has_workspace_model=ws_rec is not None,
            mlflow_tracking_uri=cfg.mlflow_tracking_uri,
        )

    def segment_dataset(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: SegmentRequest,
        settings: Optional[BackendSettings] = None,
    ) -> SegmentResponse:
        cfg = settings or get_backend_settings()
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status == "active",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Active dataset not found in this workspace.")
        if ds.processing_status != "completed":
            raise InvalidInputError(f"Dataset is not ready (status='{ds.processing_status}').")

        key = ds.normalized_storage_key or ds.storage_key
        if not key:
            raise InvalidInputError("Dataset has no stored data.")

        storage = get_object_storage(cfg)
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(key)))

        model, model_rec = self._resolve_model(
            db,
            org_id=ctx.organization.id,
            workspace_id=workspace_id,
            prefer_source=payload.prefer_model_source,
            settings=cfg,
            task="clustering",
        )
        meta_json = dict(model_rec.metrics_json or {})
        feature_cols = list(model_rec.feature_cols_json or [])
        num_cols = list(meta_json.get("num_cols") or [])
        cat_cols = list(meta_json.get("cat_cols") or [])
        n_clusters = int(meta_json.get("n_clusters", 6))
        reference_profiles = dict(meta_json.get("cluster_profiles") or {})

        normalized = normalize_clustering_dataframe(
            raw_df,
            feature_cols=feature_cols,
            num_cols=num_cols,
            cat_cols=cat_cols,
            column_mapping=payload.column_mapping,
        )
        result = assign_clusters(
            model,
            normalized,
            feature_cols=feature_cols,
            n_clusters=n_clusters,
            reference_profiles=reference_profiles,
            top_k=payload.top_k,
        )

        pred_rec = MLPredictionRecord(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            user_id=actor.id,
            model_name=model_rec.model_name,
            model_source=model_rec.model_source,
            model_version=model_rec.version,
            horizon=result.total_rows,
            predictions_json=_json_safe(result.assignments),
            metrics_json=_json_safe(
                {
                    "n_clusters": result.n_clusters,
                    "clusters": result.clusters,
                }
            ),
        )
        db.add(pred_rec)
        db.add(
            UsageRecord(
                organization_id=ctx.organization.id,
                workspace_id=workspace_id,
                user_id=actor.id,
                event_type="ml_cluster",
                model=f"{model_rec.model_name}:{model_rec.version}",
                metadata_json=_json_safe(
                    {
                        "dataset_id": str(dataset_id),
                        "model_source": model_rec.model_source,
                        "total_rows": result.total_rows,
                        "n_clusters": result.n_clusters,
                    }
                ),
            )
        )
        db.flush()

        return SegmentResponse(
            prediction_id=pred_rec.id,
            dataset_id=dataset_id,
            model_source=model_rec.model_source,  # type: ignore[arg-type]
            model_name=model_rec.model_name,
            model_version=model_rec.version,
            algorithm=model_rec.algorithm,
            n_clusters=result.n_clusters,
            total_rows=result.total_rows,
            resolved_columns=normalized.resolved_columns,
            clusters=[ClusterSummaryItem(**c) for c in result.clusters],
            assignments=[ClusterAssignmentItem(**a) for a in result.assignments],
            cluster_profiles=result.reference_profiles,
        )

    def create_training_run(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: RetrainRequest,
    ) -> MLTrainingRun:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:write"
        )
        ds = db.execute(
            select(Dataset).where(
                Dataset.id == dataset_id,
                Dataset.organization_id == ctx.organization.id,
                Dataset.workspace_id == workspace_id,
                Dataset.status == "active",
            )
        ).scalar_one_or_none()
        if ds is None:
            raise DocumentNotFoundError("Active dataset not found in this workspace.")

        if payload.task == "anomaly":
            task_name = "anomaly"
            prefix = "dcr_nexus_anomaly_ws_"
        elif payload.task == "classification":
            task_name = "classification"
            prefix = "dcr_nexus_classification_ws_"
        elif payload.task == "clustering":
            task_name = "clustering"
            prefix = "dcr_nexus_clustering_ws_"
        else:
            task_name = "forecasting"
            prefix = "dcr_nexus_forecast_ws_"
        run = MLTrainingRun(
            organization_id=ctx.organization.id,
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            created_by=actor.id,
            model_name=f"{prefix}{workspace_id.hex[:8]}",
            task=task_name,
            status="queued",
            promoted=False,
            column_mapping_json={
                "column_mapping": payload.column_mapping,
                "freq": payload.freq,
                "min_history_periods": payload.min_history_periods,
                "contamination": payload.contamination,
                "target_col": payload.target_col,
                "n_clusters": payload.n_clusters,
            },
        )
        db.add(run)
        db.commit()
        return run

    def get_training_run(
        self, db: Session, actor: User, workspace_id: uuid.UUID, run_id: uuid.UUID
    ) -> TrainingRunResponse:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        run = db.execute(
            select(MLTrainingRun).where(
                MLTrainingRun.id == run_id,
                MLTrainingRun.organization_id == ctx.organization.id,
                MLTrainingRun.workspace_id == workspace_id,
            )
        ).scalar_one_or_none()
        if run is None:
            raise DocumentNotFoundError("Training run not found in this workspace.")
        return _to_training_run_response(run)

    def get_latest_ml_state(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        task: str,
    ) -> Dict[str, Any]:
        ctx = authorize_workspace(
            db, user=actor, workspace_id=workspace_id, required_permission="datasets:read"
        )
        task_norm = "forecasting" if task == "forecast" else task
        name_token = "forecast" if task == "forecast" else task

        preds = (
            db.execute(
                select(MLPredictionRecord)
                .where(
                    MLPredictionRecord.organization_id == ctx.organization.id,
                    MLPredictionRecord.workspace_id == workspace_id,
                    MLPredictionRecord.dataset_id == dataset_id,
                )
                .order_by(MLPredictionRecord.created_at.desc())
                .limit(25)
            )
            .scalars()
            .all()
        )
        latest_pred = next((p for p in preds if name_token in (p.model_name or "").lower()), None)

        latest_run = db.execute(
            select(MLTrainingRun)
            .where(
                MLTrainingRun.organization_id == ctx.organization.id,
                MLTrainingRun.workspace_id == workspace_id,
                MLTrainingRun.dataset_id == dataset_id,
                MLTrainingRun.task == task_norm,
            )
            .order_by(MLTrainingRun.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()

        pred_payload: Optional[Dict[str, Any]] = None
        if latest_pred is not None:
            m = dict(latest_pred.metrics_json or {})
            if task == "forecast":
                pred_payload = {
                    "prediction_id": str(latest_pred.id),
                    "dataset_id": str(latest_pred.dataset_id),
                    "model_source": latest_pred.model_source,
                    "model_name": latest_pred.model_name,
                    "model_version": latest_pred.model_version,
                    "horizon": latest_pred.horizon,
                    "predictions": latest_pred.predictions_json or [],
                }
            elif task == "anomaly":
                pred_payload = {
                    "prediction_id": str(latest_pred.id),
                    "dataset_id": str(latest_pred.dataset_id),
                    "model_source": latest_pred.model_source,
                    "model_name": latest_pred.model_name,
                    "model_version": latest_pred.model_version,
                    "total_rows": latest_pred.horizon,
                    "top_anomalies": latest_pred.predictions_json or [],
                    "min_score": m.get("min_score", 0.0),
                    "max_score": m.get("max_score", 0.0),
                    "mean_score": m.get("mean_score", 0.0),
                    **m,
                }
            elif task == "classification":
                pred_payload = {
                    "prediction_id": str(latest_pred.id),
                    "dataset_id": str(latest_pred.dataset_id),
                    "model_source": latest_pred.model_source,
                    "model_name": latest_pred.model_name,
                    "model_version": latest_pred.model_version,
                    "total_rows": latest_pred.horizon,
                    "top_predictions": latest_pred.predictions_json or [],
                    **m,
                }
            else:
                pred_payload = {
                    "prediction_id": str(latest_pred.id),
                    "dataset_id": str(latest_pred.dataset_id),
                    "model_source": latest_pred.model_source,
                    "model_name": latest_pred.model_name,
                    "model_version": latest_pred.model_version,
                    "total_rows": latest_pred.horizon,
                    "assignments": latest_pred.predictions_json or [],
                    **m,
                }

        return {
            "latest_prediction": pred_payload,
            "latest_training_run": (
                _to_training_run_response(latest_run).model_dump(mode="json")
                if latest_run is not None
                else None
            ),
        }


def _to_training_run_response(run: MLTrainingRun) -> TrainingRunResponse:
    return TrainingRunResponse(
        id=run.id,
        organization_id=run.organization_id,
        workspace_id=run.workspace_id,
        dataset_id=run.dataset_id,
        model_name=run.model_name,
        task=run.task,
        status=run.status,
        promoted=run.promoted,
        rejection_reason=run.rejection_reason,
        mlflow_run_id=run.mlflow_run_id,
        model_version=run.model_version,
        metrics=dict(run.metrics_json or {}),
        error_message=run.error_message,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
    )


def execute_workspace_retraining_job(
    *,
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    """Execute company-specific XGBoost retraining, MLflow logging, and metric-gated promotion."""
    org_uuid = uuid.UUID(organization_id)
    ws_uuid = uuid.UUID(workspace_id)
    ds_uuid = uuid.UUID(dataset_id)
    run_uuid = uuid.UUID(run_id)

    cfg = get_backend_settings()
    factory = get_session_factory()
    storage = get_object_storage(cfg)

    with factory() as db:
        set_rls_tenant_context(db, org_uuid)
        run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
        ds = db.execute(select(Dataset).where(Dataset.id == ds_uuid)).scalar_one_or_none()
        if run is None or ds is None:
            return {"status": "missing"}
        run.status = "running"
        run.started_at = _utc_now()
        cfg_json = dict(run.column_mapping_json or {})
        ds_key = ds.normalized_storage_key or ds.storage_key or ""
        db.commit()

    try:
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(ds_key)))
        normalized = normalize_forecast_dataframe(
            raw_df,
            column_mapping=cfg_json.get("column_mapping"),
            freq=cfg_json.get("freq", "D"),
        )
        outcome = train_workspace_forecast_model(
            normalized,
            min_history_periods=int(cfg_json.get("min_history_periods", 35)),
        )

        version = f"ws-{_utc_now().strftime('%Y%m%d%H%M%S')}"
        model_name = f"dcr_nexus_forecast_ws_{ws_uuid.hex[:8]}"
        mlflow_run_id, mlflow_uri = _log_to_mlflow(
            settings=cfg,
            experiment_name=f"workspace_{ws_uuid.hex}",
            run_name=f"retrain_{version}",
            params={
                "organization_id": organization_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "train_rows": outcome.train_rows,
                "val_rows": outcome.val_rows,
            },
            metrics=outcome.metrics,
            model=outcome.model,
            registered_model_name=model_name if outcome.promoted else None,
        )

        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one()
            run.mlflow_run_id = mlflow_run_id
            run.model_version = version
            run.metrics_json = outcome.metrics
            run.promoted = outcome.promoted
            run.rejection_reason = outcome.rejection_reason
            run.status = "completed" if outcome.promoted else "rejected"
            run.completed_at = _utc_now()

            if outcome.promoted:
                model_dir = Path(cfg.ml_workspace_models_dir) / org_uuid.hex / ws_uuid.hex / version
                model_dir.mkdir(parents=True, exist_ok=True)
                artifact_path = model_dir / "model.joblib"
                joblib.dump(outcome.model, artifact_path)

                prior = (
                    db.execute(
                        select(MLModelRecord).where(
                            MLModelRecord.organization_id == org_uuid,
                            MLModelRecord.workspace_id == ws_uuid,
                            MLModelRecord.task == "forecasting",
                            MLModelRecord.model_source == "workspace",
                            MLModelRecord.is_active.is_(True),
                        )
                    )
                    .scalars()
                    .all()
                )
                for old in prior:
                    old.is_active = False

                db.add(
                    MLModelRecord(
                        organization_id=org_uuid,
                        workspace_id=ws_uuid,
                        created_by=run.created_by,
                        model_name=model_name,
                        task="forecasting",
                        algorithm="xgboost_regressor",
                        model_source="workspace",
                        version=version,
                        mlflow_run_id=mlflow_run_id,
                        mlflow_model_uri=mlflow_uri,
                        artifact_path=str(artifact_path),
                        feature_cols_json=FEATURE_COLS,
                        metrics_json=_json_safe({**outcome.metrics, "family_mapping": outcome.family_mapping}),
                        is_active=True,
                    )
                )

            db.add(
                AuditLog(
                    actor_user_id=run.created_by,
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    action="ml.retrain",
                    resource_type="ml_training_run",
                    resource_id=str(run_uuid),
                    outcome="success",
                    metadata_json={"promoted": outcome.promoted, "version": version},
                )
            )
            db.add(
                UsageRecord(
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    user_id=run.created_by,
                    event_type="ml_retrain",
                    model=f"{model_name}:{version}",
                    metadata_json={"promoted": outcome.promoted, "train_rows": outcome.train_rows},
                )
            )
            db.commit()

        return {"status": "completed" if outcome.promoted else "rejected", "promoted": outcome.promoted}
    except Exception as exc:
        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
            if run is not None:
                run.status = "failed"
                run.error_message = str(exc)[:1000]
                run.completed_at = _utc_now()
                db.commit()
        raise


def execute_workspace_classification_retraining_job(
    *,
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    """Execute company-specific HistGradientBoostingClassifier retraining, MLflow logging, and promotion."""
    org_uuid = uuid.UUID(organization_id)
    ws_uuid = uuid.UUID(workspace_id)
    ds_uuid = uuid.UUID(dataset_id)
    run_uuid = uuid.UUID(run_id)

    cfg = get_backend_settings()
    factory = get_session_factory()
    storage = get_object_storage(cfg)

    with factory() as db:
        set_rls_tenant_context(db, org_uuid)
        run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
        ds = db.execute(select(Dataset).where(Dataset.id == ds_uuid)).scalar_one_or_none()
        if run is None or ds is None:
            return {"status": "missing"}
        run.status = "running"
        run.started_at = _utc_now()
        cfg_json = dict(run.column_mapping_json or {})
        ds_key = ds.normalized_storage_key or ds.storage_key or ""
        db.commit()

    try:
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(ds_key)))
        outcome = train_workspace_classifier(
            raw_df,
            target_col=cfg_json.get("target_col"),
        )

        version = f"ws-{_utc_now().strftime('%Y%m%d%H%M%S')}"
        model_name = f"dcr_nexus_classification_ws_{ws_uuid.hex[:8]}"
        mlflow_run_id, mlflow_uri = _log_to_mlflow(
            settings=cfg,
            experiment_name=f"workspace_{ws_uuid.hex}_classification",
            run_name=f"retrain_{version}",
            params={
                "organization_id": organization_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "target_col": outcome.target_col,
                "train_rows": outcome.train_rows,
                "val_rows": outcome.val_rows,
            },
            metrics=outcome.metrics,
            model=outcome.model,
            registered_model_name=model_name if outcome.promoted else None,
        )

        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one()
            run.mlflow_run_id = mlflow_run_id
            run.model_version = version
            run.metrics_json = outcome.metrics
            run.promoted = outcome.promoted
            run.rejection_reason = outcome.rejection_reason
            run.status = "completed" if outcome.promoted else "rejected"
            run.completed_at = _utc_now()

            if outcome.promoted:
                model_dir = Path(cfg.ml_workspace_models_dir) / org_uuid.hex / ws_uuid.hex / "classification" / version
                model_dir.mkdir(parents=True, exist_ok=True)
                artifact_path = model_dir / "model.joblib"
                joblib.dump(outcome.model, artifact_path)

                prior = (
                    db.execute(
                        select(MLModelRecord).where(
                            MLModelRecord.organization_id == org_uuid,
                            MLModelRecord.workspace_id == ws_uuid,
                            MLModelRecord.task == "classification",
                            MLModelRecord.model_source == "workspace",
                            MLModelRecord.is_active.is_(True),
                        )
                    )
                    .scalars()
                    .all()
                )
                for old in prior:
                    old.is_active = False

                db.add(
                    MLModelRecord(
                        organization_id=org_uuid,
                        workspace_id=ws_uuid,
                        created_by=run.created_by,
                        model_name=model_name,
                        task="classification",
                        algorithm="HistGradientBoostingClassifier",
                        model_source="workspace",
                        version=version,
                        mlflow_run_id=mlflow_run_id,
                        mlflow_model_uri=mlflow_uri,
                        artifact_path=str(artifact_path),
                        feature_cols_json=outcome.feature_cols,
                        metrics_json={
                            **outcome.metrics,
                            "num_cols": outcome.num_cols,
                            "cat_cols": outcome.cat_cols,
                            "positive_label": 1,
                        },
                        is_active=True,
                    )
                )

            db.add(
                AuditLog(
                    actor_user_id=run.created_by,
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    action="ml.retrain",
                    resource_type="ml_training_run",
                    resource_id=str(run_uuid),
                    outcome="success",
                    metadata_json={"task": "classification", "promoted": outcome.promoted, "version": version},
                )
            )
            db.add(
                UsageRecord(
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    user_id=run.created_by,
                    event_type="ml_retrain",
                    model=f"{model_name}:{version}",
                    metadata_json={"task": "classification", "promoted": outcome.promoted, "train_rows": outcome.train_rows},
                )
            )
            db.commit()

        return {"status": "completed" if outcome.promoted else "rejected", "promoted": outcome.promoted}
    except Exception as exc:
        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
            if run is not None:
                run.status = "failed"
                run.error_message = str(exc)[:1000]
                run.completed_at = _utc_now()
                db.commit()
        raise


def execute_workspace_anomaly_retraining_job(
    *,
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    """Execute company-specific IsolationForest retraining, MLflow logging, and promotion."""
    org_uuid = uuid.UUID(organization_id)
    ws_uuid = uuid.UUID(workspace_id)
    ds_uuid = uuid.UUID(dataset_id)
    run_uuid = uuid.UUID(run_id)

    cfg = get_backend_settings()
    factory = get_session_factory()
    storage = get_object_storage(cfg)

    with factory() as db:
        set_rls_tenant_context(db, org_uuid)
        run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
        ds = db.execute(select(Dataset).where(Dataset.id == ds_uuid)).scalar_one_or_none()
        if run is None or ds is None:
            return {"status": "missing"}
        run.status = "running"
        run.started_at = _utc_now()
        cfg_json = dict(run.column_mapping_json or {})
        ds_key = ds.normalized_storage_key or ds.storage_key or ""
        db.commit()

    try:
        _, base_meta, _ = _load_base_artifact(cfg, task="anomaly")
        feature_cols = list(base_meta.get("feature_cols") or ["Time", "Amount"])
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(ds_key)))
        normalized = normalize_anomaly_dataframe(
            raw_df,
            feature_cols=feature_cols,
            column_mapping=cfg_json.get("column_mapping"),
        )
        outcome = train_workspace_anomaly_model(
            normalized,
            feature_cols=feature_cols,
            contamination=float(cfg_json.get("contamination", 0.02)),
        )

        version = f"ws-{_utc_now().strftime('%Y%m%d%H%M%S')}"
        model_name = f"dcr_nexus_anomaly_ws_{ws_uuid.hex[:8]}"
        mlflow_run_id, mlflow_uri = _log_to_mlflow(
            settings=cfg,
            experiment_name=f"workspace_{ws_uuid.hex}_anomaly",
            run_name=f"retrain_{version}",
            params={
                "organization_id": organization_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "train_rows": outcome.train_rows,
                "holdout_rows": outcome.holdout_rows,
            },
            metrics=outcome.metrics,
            model=outcome.model,
            registered_model_name=model_name if outcome.promoted else None,
        )

        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one()
            run.mlflow_run_id = mlflow_run_id
            run.model_version = version
            run.metrics_json = outcome.metrics
            run.promoted = outcome.promoted
            run.rejection_reason = outcome.rejection_reason
            run.status = "completed" if outcome.promoted else "rejected"
            run.completed_at = _utc_now()

            if outcome.promoted:
                model_dir = Path(cfg.ml_workspace_models_dir) / org_uuid.hex / ws_uuid.hex / "anomaly" / version
                model_dir.mkdir(parents=True, exist_ok=True)
                artifact_path = model_dir / "model.joblib"
                joblib.dump(outcome.model, artifact_path)

                prior = (
                    db.execute(
                        select(MLModelRecord).where(
                            MLModelRecord.organization_id == org_uuid,
                            MLModelRecord.workspace_id == ws_uuid,
                            MLModelRecord.task == "anomaly",
                            MLModelRecord.model_source == "workspace",
                            MLModelRecord.is_active.is_(True),
                        )
                    )
                    .scalars()
                    .all()
                )
                for old in prior:
                    old.is_active = False

                db.add(
                    MLModelRecord(
                        organization_id=org_uuid,
                        workspace_id=ws_uuid,
                        created_by=run.created_by,
                        model_name=model_name,
                        task="anomaly",
                        algorithm="IsolationForest",
                        model_source="workspace",
                        version=version,
                        mlflow_run_id=mlflow_run_id,
                        mlflow_model_uri=mlflow_uri,
                        artifact_path=str(artifact_path),
                        feature_cols_json=feature_cols,
                        metrics_json=_json_safe({**outcome.metrics, "score_direction": "higher_is_more_anomalous"}),
                        is_active=True,
                    )
                )

            db.add(
                AuditLog(
                    actor_user_id=run.created_by,
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    action="ml.retrain",
                    resource_type="ml_training_run",
                    resource_id=str(run_uuid),
                    outcome="success",
                    metadata_json={"task": "anomaly", "promoted": outcome.promoted, "version": version},
                )
            )
            db.add(
                UsageRecord(
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    user_id=run.created_by,
                    event_type="ml_retrain",
                    model=f"{model_name}:{version}",
                    metadata_json={"task": "anomaly", "promoted": outcome.promoted, "train_rows": outcome.train_rows},
                )
            )
            db.commit()

        return {"status": "completed" if outcome.promoted else "rejected", "promoted": outcome.promoted}
    except Exception as exc:
        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
            if run is not None:
                run.status = "failed"
                run.error_message = str(exc)[:1000]
                run.completed_at = _utc_now()
                db.commit()
        raise


def execute_workspace_classification_retraining_job(
    *,
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    """Execute company-specific HistGradientBoostingClassifier retraining, MLflow logging, and promotion."""
    org_uuid = uuid.UUID(organization_id)
    ws_uuid = uuid.UUID(workspace_id)
    ds_uuid = uuid.UUID(dataset_id)
    run_uuid = uuid.UUID(run_id)

    cfg = get_backend_settings()
    factory = get_session_factory()
    storage = get_object_storage(cfg)

    with factory() as db:
        set_rls_tenant_context(db, org_uuid)
        run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
        ds = db.execute(select(Dataset).where(Dataset.id == ds_uuid)).scalar_one_or_none()
        if run is None or ds is None:
            return {"status": "missing"}
        run.status = "running"
        run.started_at = _utc_now()
        cfg_json = dict(run.column_mapping_json or {})
        ds_key = ds.normalized_storage_key or ds.storage_key or ""
        db.commit()

    try:
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(ds_key)))
        outcome = train_workspace_classifier(
            raw_df,
            target_col=cfg_json.get("target_col"),
        )

        version = f"ws-{_utc_now().strftime('%Y%m%d%H%M%S')}"
        model_name = f"dcr_nexus_classification_ws_{ws_uuid.hex[:8]}"
        mlflow_run_id, mlflow_uri = _log_to_mlflow(
            settings=cfg,
            experiment_name=f"workspace_{ws_uuid.hex}_classification",
            run_name=f"retrain_{version}",
            params={
                "organization_id": organization_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "target_col": outcome.target_col,
                "train_rows": outcome.train_rows,
                "val_rows": outcome.val_rows,
            },
            metrics=outcome.metrics,
            model=outcome.model,
            registered_model_name=model_name if outcome.promoted else None,
        )

        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one()
            run.mlflow_run_id = mlflow_run_id
            run.model_version = version
            run.metrics_json = outcome.metrics
            run.promoted = outcome.promoted
            run.rejection_reason = outcome.rejection_reason
            run.status = "completed" if outcome.promoted else "rejected"
            run.completed_at = _utc_now()

            if outcome.promoted:
                model_dir = Path(cfg.ml_workspace_models_dir) / org_uuid.hex / ws_uuid.hex / "classification" / version
                model_dir.mkdir(parents=True, exist_ok=True)
                artifact_path = model_dir / "model.joblib"
                joblib.dump(outcome.model, artifact_path)

                prior = (
                    db.execute(
                        select(MLModelRecord).where(
                            MLModelRecord.organization_id == org_uuid,
                            MLModelRecord.workspace_id == ws_uuid,
                            MLModelRecord.task == "classification",
                            MLModelRecord.model_source == "workspace",
                            MLModelRecord.is_active.is_(True),
                        )
                    )
                    .scalars()
                    .all()
                )
                for old in prior:
                    old.is_active = False

                db.add(
                    MLModelRecord(
                        organization_id=org_uuid,
                        workspace_id=ws_uuid,
                        created_by=run.created_by,
                        model_name=model_name,
                        task="classification",
                        algorithm="HistGradientBoostingClassifier",
                        model_source="workspace",
                        version=version,
                        mlflow_run_id=mlflow_run_id,
                        mlflow_model_uri=mlflow_uri,
                        artifact_path=str(artifact_path),
                        feature_cols_json=outcome.feature_cols,
                        metrics_json={
                            **outcome.metrics,
                            "num_cols": outcome.num_cols,
                            "cat_cols": outcome.cat_cols,
                            "positive_label": 1,
                        },
                        is_active=True,
                    )
                )

            db.add(
                AuditLog(
                    actor_user_id=run.created_by,
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    action="ml.retrain",
                    resource_type="ml_training_run",
                    resource_id=str(run_uuid),
                    outcome="success",
                    metadata_json={"task": "classification", "promoted": outcome.promoted, "version": version},
                )
            )
            db.add(
                UsageRecord(
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    user_id=run.created_by,
                    event_type="ml_retrain",
                    model=f"{model_name}:{version}",
                    metadata_json={"task": "classification", "promoted": outcome.promoted, "train_rows": outcome.train_rows},
                )
            )
            db.commit()

        return {"status": "completed" if outcome.promoted else "rejected", "promoted": outcome.promoted}
    except Exception as exc:
        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
            if run is not None:
                run.status = "failed"
                run.error_message = str(exc)[:1000]
                run.completed_at = _utc_now()
                db.commit()
        raise


def execute_workspace_clustering_retraining_job(
    *,
    run_id: str,
    organization_id: str,
    workspace_id: str,
    dataset_id: str,
) -> dict:
    """Execute company-specific KMeans clustering retraining, MLflow logging, and promotion."""
    org_uuid = uuid.UUID(organization_id)
    ws_uuid = uuid.UUID(workspace_id)
    ds_uuid = uuid.UUID(dataset_id)
    run_uuid = uuid.UUID(run_id)

    cfg = get_backend_settings()
    factory = get_session_factory()
    storage = get_object_storage(cfg)

    with factory() as db:
        set_rls_tenant_context(db, org_uuid)
        run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
        ds = db.execute(select(Dataset).where(Dataset.id == ds_uuid)).scalar_one_or_none()
        if run is None or ds is None:
            return {"status": "missing"}
        run.status = "running"
        run.started_at = _utc_now()
        cfg_json = dict(run.column_mapping_json or {})
        ds_key = ds.normalized_storage_key or ds.storage_key or ""
        db.commit()

    try:
        raw_df = pd.read_csv(io.BytesIO(storage.get_bytes(ds_key)))
        outcome = train_workspace_cluster_model(
            raw_df,
            n_clusters=cfg_json.get("n_clusters"),
        )

        version = f"ws-{_utc_now().strftime('%Y%m%d%H%M%S')}"
        model_name = f"dcr_nexus_clustering_ws_{ws_uuid.hex[:8]}"
        mlflow_run_id, mlflow_uri = _log_to_mlflow(
            settings=cfg,
            experiment_name=f"workspace_{ws_uuid.hex}_clustering",
            run_name=f"retrain_{version}",
            params={
                "organization_id": organization_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "n_clusters": outcome.n_clusters,
                "train_rows": outcome.train_rows,
            },
            metrics=outcome.metrics,
            model=outcome.model,
            registered_model_name=model_name if outcome.promoted else None,
        )

        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one()
            run.mlflow_run_id = mlflow_run_id
            run.model_version = version
            run.metrics_json = outcome.metrics
            run.promoted = outcome.promoted
            run.rejection_reason = outcome.rejection_reason
            run.status = "completed" if outcome.promoted else "rejected"
            run.completed_at = _utc_now()

            if outcome.promoted:
                model_dir = Path(cfg.ml_workspace_models_dir) / org_uuid.hex / ws_uuid.hex / "clustering" / version
                model_dir.mkdir(parents=True, exist_ok=True)
                artifact_path = model_dir / "model.joblib"
                joblib.dump(outcome.model, artifact_path)

                prior = (
                    db.execute(
                        select(MLModelRecord).where(
                            MLModelRecord.organization_id == org_uuid,
                            MLModelRecord.workspace_id == ws_uuid,
                            MLModelRecord.task == "clustering",
                            MLModelRecord.model_source == "workspace",
                            MLModelRecord.is_active.is_(True),
                        )
                    )
                    .scalars()
                    .all()
                )
                for old in prior:
                    old.is_active = False

                db.add(
                    MLModelRecord(
                        organization_id=org_uuid,
                        workspace_id=ws_uuid,
                        created_by=run.created_by,
                        model_name=model_name,
                        task="clustering",
                        algorithm="KMeans",
                        model_source="workspace",
                        version=version,
                        mlflow_run_id=mlflow_run_id,
                        mlflow_model_uri=mlflow_uri,
                        artifact_path=str(artifact_path),
                        feature_cols_json=outcome.feature_cols,
                        metrics_json=_json_safe(
                            {
                                **outcome.metrics,
                                "num_cols": outcome.num_cols,
                                "cat_cols": outcome.cat_cols,
                                "cluster_profiles": outcome.cluster_profiles,
                            }
                        ),
                        is_active=True,
                    )
                )

            db.add(
                AuditLog(
                    actor_user_id=run.created_by,
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    action="ml.retrain",
                    resource_type="ml_training_run",
                    resource_id=str(run_uuid),
                    outcome="success",
                    metadata_json={"task": "clustering", "promoted": outcome.promoted, "version": version},
                )
            )
            db.add(
                UsageRecord(
                    organization_id=org_uuid,
                    workspace_id=ws_uuid,
                    user_id=run.created_by,
                    event_type="ml_retrain",
                    model=f"{model_name}:{version}",
                    metadata_json={"task": "clustering", "promoted": outcome.promoted, "train_rows": outcome.train_rows},
                )
            )
            db.commit()

        return {"status": "completed" if outcome.promoted else "rejected", "promoted": outcome.promoted}
    except Exception as exc:
        with factory() as db:
            set_rls_tenant_context(db, org_uuid)
            run = db.execute(select(MLTrainingRun).where(MLTrainingRun.id == run_uuid)).scalar_one_or_none()
            if run is not None:
                run.status = "failed"
                run.error_message = str(exc)[:1000]
                run.completed_at = _utc_now()
                db.commit()
        raise
