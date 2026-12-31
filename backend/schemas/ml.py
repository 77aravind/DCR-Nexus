"""Stage 5 ML & Predictive Analytics Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class ForecastRequest(BaseModel):
    horizon: int = Field(default=7, ge=1, le=90, description="Number of future periods to forecast.")
    freq: Literal["D", "W", "M"] = Field(default="D", description="Aggregation frequency.")
    column_mapping: Dict[str, str] = Field(
        default_factory=dict,
        description="Optional mapping from canonical names (date, sales, family, store_nbr, onpromotion) to dataset columns.",
    )
    prefer_model_source: Literal["auto", "base", "workspace"] = Field(
        default="auto",
        description="Model routing preference: auto uses active workspace model if available, else base.",
    )


class ForecastPoint(BaseModel):
    date: str
    store_nbr: int
    family: str
    predicted_value: float


class ForecastResponse(BaseModel):
    prediction_id: uuid.UUID
    dataset_id: uuid.UUID
    model_source: Literal["base", "workspace"]
    model_name: str
    model_version: str
    algorithm: str
    freq: str
    horizon: int
    resolved_columns: Dict[str, Optional[str]] = Field(default_factory=dict)
    model_metrics: Dict[str, Any] = Field(default_factory=dict)
    predictions: List[ForecastPoint] = Field(default_factory=list)


class ModelStatusResponse(BaseModel):
    workspace_id: uuid.UUID
    active_model_source: Literal["base", "workspace"]
    active_model_name: str
    active_model_version: str
    active_metrics: Dict[str, Any] = Field(default_factory=dict)
    base_model_name: str
    base_model_version: str
    has_workspace_model: bool
    mlflow_tracking_uri: str


class RetrainRequest(BaseModel):
    task: Literal["forecast", "anomaly", "classification", "clustering"] = Field(default="forecast")
    freq: Literal["D", "W", "M"] = Field(default="D")
    column_mapping: Dict[str, str] = Field(default_factory=dict)
    min_history_periods: int = Field(default=35, ge=28, le=365)
    contamination: float = Field(default=0.02, gt=0.0, le=0.25)
    target_col: Optional[str] = Field(default=None, description="Target label column for classification retraining.")
    n_clusters: Optional[int] = Field(default=None, ge=2, le=20, description="Optional fixed cluster count for clustering retraining.")


class AnomalyDetectRequest(BaseModel):
    column_mapping: Dict[str, str] = Field(default_factory=dict)
    top_k: int = Field(default=20, ge=1, le=200)
    prefer_model_source: Literal["auto", "base", "workspace"] = Field(default="auto")


class AnomalyRecordItem(BaseModel):
    row_index: int
    amount: float
    time: float
    anomaly_score: float
    is_anomaly: bool


class AnomalyDetectResponse(BaseModel):
    prediction_id: uuid.UUID
    dataset_id: uuid.UUID
    model_source: Literal["base", "workspace"]
    model_name: str
    model_version: str
    algorithm: str
    score_direction: str
    threshold: float
    total_rows: int
    anomaly_count: int
    anomaly_rate: float
    min_score: float
    max_score: float
    mean_score: float
    resolved_columns: Dict[str, Optional[str]] = Field(default_factory=dict)
    top_anomalies: List[AnomalyRecordItem] = Field(default_factory=list)


class ClassifyRequest(BaseModel):
    column_mapping: Dict[str, str] = Field(default_factory=dict)
    top_k: int = Field(default=20, ge=1, le=200)
    prefer_model_source: Literal["auto", "base", "workspace"] = Field(default="auto")


class ClassificationRecordItem(BaseModel):
    row_index: int
    probability: float
    predicted_label: int


class ClassifyResponse(BaseModel):
    prediction_id: uuid.UUID
    dataset_id: uuid.UUID
    model_source: Literal["base", "workspace"]
    model_name: str
    model_version: str
    algorithm: str
    threshold: float
    positive_label: int
    total_rows: int
    positive_count: int
    positive_rate: float
    mean_probability: float
    max_probability: float
    resolved_columns: Dict[str, Optional[str]] = Field(default_factory=dict)
    top_predictions: List[ClassificationRecordItem] = Field(default_factory=list)


class SegmentRequest(BaseModel):
    column_mapping: Dict[str, str] = Field(default_factory=dict)
    top_k: int = Field(default=50, ge=1, le=500)
    prefer_model_source: Literal["auto", "base", "workspace"] = Field(default="auto")


class ClusterSummaryItem(BaseModel):
    cluster_id: int
    count: int
    share: float
    numeric_means: Dict[str, float] = Field(default_factory=dict)


class ClusterAssignmentItem(BaseModel):
    row_index: int
    cluster_id: int


class SegmentResponse(BaseModel):
    prediction_id: uuid.UUID
    dataset_id: uuid.UUID
    model_source: Literal["base", "workspace"]
    model_name: str
    model_version: str
    algorithm: str
    n_clusters: int
    total_rows: int
    resolved_columns: Dict[str, Optional[str]] = Field(default_factory=dict)
    clusters: List[ClusterSummaryItem] = Field(default_factory=list)
    assignments: List[ClusterAssignmentItem] = Field(default_factory=list)
    reference_profiles: Dict[str, Any] = Field(default_factory=dict)


class TrainingRunResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    model_name: str
    task: str
    status: str
    promoted: bool
    rejection_reason: Optional[str] = None
    mlflow_run_id: Optional[str] = None
    model_version: Optional[str] = None
    metrics: Dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
