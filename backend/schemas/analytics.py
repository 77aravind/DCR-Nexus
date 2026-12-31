"""Stage 4 Business Intelligence (BI) analytics request and response schemas."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class KPIDefinition(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    column: str = Field(..., min_length=1)
    aggregation: Literal["sum", "avg", "min", "max", "count", "distinct_count"] = "sum"
    filter_column: Optional[str] = None
    filter_value: Optional[Any] = None


class KPIRequest(BaseModel):
    kpis: List[KPIDefinition] = Field(..., min_length=1, max_length=25)


class KPIResultItem(BaseModel):
    name: str
    column: str
    aggregation: str
    value: Optional[float] = None
    row_count_evaluated: int


class KPIResponse(BaseModel):
    dataset_id: uuid.UUID
    results: List[KPIResultItem]


class NumericColumnStats(BaseModel):
    column: str
    count: int
    null_count: int
    mean: Optional[float] = None
    std: Optional[float] = None
    min: Optional[float] = None
    q25: Optional[float] = None
    median: Optional[float] = None
    q75: Optional[float] = None
    max: Optional[float] = None


class CategoricalColumnStats(BaseModel):
    column: str
    count: int
    null_count: int
    unique_count: int
    top_values: List[Dict[str, Any]] = Field(default_factory=list)


class DescriptiveStatsResponse(BaseModel):
    dataset_id: uuid.UUID
    row_count: int
    column_count: int
    numeric_columns: List[NumericColumnStats] = Field(default_factory=list)
    categorical_columns: List[CategoricalColumnStats] = Field(default_factory=list)


class TrendRequest(BaseModel):
    date_column: str = Field(..., min_length=1)
    value_column: str = Field(..., min_length=1)
    aggregation: Literal["sum", "avg", "count", "min", "max"] = "sum"
    frequency: Literal["D", "W", "M", "Q", "Y"] = "M"


class TrendPoint(BaseModel):
    period: str
    value: Optional[float] = None
    change_from_previous: Optional[float] = None
    pct_change_from_previous: Optional[float] = None


class TrendResponse(BaseModel):
    dataset_id: uuid.UUID
    date_column: str
    value_column: str
    aggregation: str
    frequency: str
    points: List[TrendPoint] = Field(default_factory=list)
    chart_data: Dict[str, Any] = Field(default_factory=dict)


class AggregationRequest(BaseModel):
    group_by: List[str] = Field(..., min_length=1, max_length=5)
    metrics: List[KPIDefinition] = Field(..., min_length=1, max_length=10)
    sort_by: Optional[str] = None
    descending: bool = True
    limit: int = Field(default=50, ge=1, le=500)


class AggregationResponse(BaseModel):
    dataset_id: uuid.UUID
    group_by: List[str]
    rows: List[Dict[str, Any]] = Field(default_factory=list)
    chart_data: Dict[str, Any] = Field(default_factory=dict)


class CorrelationRequest(BaseModel):
    columns: Optional[List[str]] = None
    method: Literal["pearson", "spearman"] = "pearson"


class CorrelationPair(BaseModel):
    column_a: str
    column_b: str
    correlation: float


class CorrelationResponse(BaseModel):
    dataset_id: uuid.UUID
    method: str
    columns: List[str] = Field(default_factory=list)
    matrix: Dict[str, Dict[str, Optional[float]]] = Field(default_factory=dict)
    top_pairs: List[CorrelationPair] = Field(default_factory=list)


class DatasetQuestionRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)


class DatasetQuestionResponse(BaseModel):
    dataset_id: uuid.UUID
    question: str
    answer: str
    evidence: Dict[str, Any] = Field(default_factory=dict)
    structured_output: Dict[str, Any] = Field(default_factory=dict)
