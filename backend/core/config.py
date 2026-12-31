"""Application configuration and dcr_engine path integration."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DCR_ENGINE_DIR = PROJECT_ROOT / "dcr_engine"
load_dotenv(PROJECT_ROOT / ".env", override=False)


def ensure_dcr_engine_on_path() -> None:
    """Ensure dcr_engine/ is importable using its original top-level module names."""
    engine_str = str(DCR_ENGINE_DIR)
    if engine_str not in sys.path:
        sys.path.insert(0, engine_str)


ensure_dcr_engine_on_path()

from config.settings import Settings as DCRSettings, get_settings as get_dcr_settings  # noqa: E402


class BackendSettings(BaseModel):
    """FastAPI service configuration."""

    app_name: str = Field(default="DCR Nexus API")
    app_version: str = Field(default="0.2.0")
    environment: str = Field(default_factory=lambda: os.getenv("DCR_ENV", "development"))
    log_level: str = Field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    api_v1_prefix: str = Field(default="/api/v1")
    jwt_secret_key: str = Field(
        default_factory=lambda: os.getenv("JWT_SECRET_KEY", "dev-insecure-secret-change-in-production")
    )
    jwt_algorithm: str = Field(default_factory=lambda: os.getenv("JWT_ALGORITHM", "HS256"))
    access_token_expire_minutes: int = Field(
        default_factory=lambda: int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
    )
    refresh_token_expire_days: int = Field(
        default_factory=lambda: int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))
    )
    cors_origins: List[str] = Field(
        default_factory=lambda: [
            origin.strip()
            for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:5173").split(",")
            if origin.strip()
        ]
    )

    # Stage 3: Object Storage (S3 / MinIO) & Celery / Redis
    storage_backend: str = Field(default_factory=lambda: os.getenv("STORAGE_BACKEND", "s3"))
    s3_endpoint_url: Optional[str] = Field(default_factory=lambda: os.getenv("S3_ENDPOINT_URL") or None)
    s3_access_key: str = Field(default_factory=lambda: os.getenv("S3_ACCESS_KEY", ""))
    s3_secret_key: str = Field(default_factory=lambda: os.getenv("S3_SECRET_KEY", ""))
    s3_bucket: str = Field(default_factory=lambda: os.getenv("S3_BUCKET", "dcr-nexus-data"))
    s3_region: str = Field(default_factory=lambda: os.getenv("S3_REGION", "us-east-1"))
    local_storage_dir: str = Field(
        default_factory=lambda: os.getenv("LOCAL_STORAGE_DIR", str(PROJECT_ROOT / "data" / "object_storage"))
    )
    max_upload_size_mb: int = Field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_SIZE_MB", "50")))

    celery_broker_url: str = Field(default_factory=lambda: os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0"))
    celery_result_backend: str = Field(
        default_factory=lambda: os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")
    )
    celery_task_always_eager: bool = Field(
        default_factory=lambda: os.getenv("CELERY_TASK_ALWAYS_EAGER", "false").lower() in ("1", "true", "yes")
    )

    # Stage 5: MLflow & Forecasting Artifacts
    ml_base_artifact_dir: str = Field(
        default_factory=lambda: os.getenv(
            "ML_BASE_ARTIFACT_DIR", str(PROJECT_ROOT / "artifacts" / "models" / "forecast_base_v1")
        )
    )
    ml_anomaly_base_artifact_dir: str = Field(
        default_factory=lambda: os.getenv(
            "ML_ANOMALY_BASE_ARTIFACT_DIR", str(PROJECT_ROOT / "artifacts" / "models" / "anomaly_base_v1")
        )
    )
    ml_classification_base_artifact_dir: str = Field(
        default_factory=lambda: os.getenv(
            "ML_CLASSIFICATION_BASE_ARTIFACT_DIR",
            str(PROJECT_ROOT / "artifacts" / "models" / "classification_base_v1"),
        )
    )
    ml_clustering_base_artifact_dir: str = Field(
        default_factory=lambda: os.getenv(
            "ML_CLUSTERING_BASE_ARTIFACT_DIR",
            str(PROJECT_ROOT / "artifacts" / "models" / "clustering_base_v1"),
        )
    )
    ml_workspace_models_dir: str = Field(
        default_factory=lambda: os.getenv(
            "ML_WORKSPACE_MODELS_DIR", str(PROJECT_ROOT / "data" / "ml_models")
        )
    )
    mlflow_tracking_uri: str = Field(
        default_factory=lambda: os.getenv(
            "MLFLOW_TRACKING_URI", (PROJECT_ROOT / "data" / "mlruns").as_uri()
        )
    )


def get_backend_settings() -> BackendSettings:
    return BackendSettings()


def load_dcr_settings() -> DCRSettings:
    return get_dcr_settings()

