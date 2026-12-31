"""Deterministic Business Intelligence (BI) analytics engine over uploaded datasets."""

from __future__ import annotations

import io
import math
import uuid
from typing import Any, Dict, List, Optional

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import BackendSettings
from backend.core.errors import DocumentNotFoundError, InvalidInputError
from backend.db.models import Dataset, UsageRecord, User
from backend.schemas.analytics import (
    AggregationRequest,
    AggregationResponse,
    CategoricalColumnStats,
    CorrelationPair,
    CorrelationRequest,
    CorrelationResponse,
    DatasetQuestionResponse,
    DescriptiveStatsResponse,
    KPIDefinition,
    KPIRequest,
    KPIResponse,
    KPIResultItem,
    NumericColumnStats,
    TrendPoint,
    TrendRequest,
    TrendResponse,
)
from backend.services.rbac_service import authorize_workspace
from backend.services.storage_service import get_object_storage


def _safe_float(val: Any) -> Optional[float]:
    if val is None or pd.isna(val):
        return None
    f = float(val)
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, 6)


def _require_columns(df: pd.DataFrame, cols: List[str]) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise InvalidInputError(f"Column(s) not found in dataset: {missing}")


def _compute_single_kpi(df: pd.DataFrame, kpi: KPIDefinition) -> KPIResultItem:
    _require_columns(df, [kpi.column])
    work = df
    if kpi.filter_column is not None:
        _require_columns(df, [kpi.filter_column])
        work = df[df[kpi.filter_column] == kpi.filter_value]

    series = work[kpi.column]
    row_count = int(len(work))
    val: Optional[float] = None

    if kpi.aggregation == "count":
        val = float(series.notna().sum())
    elif kpi.aggregation == "distinct_count":
        val = float(series.nunique(dropna=True))
    else:
        num = pd.to_numeric(series, errors="coerce").dropna()
        if len(num) > 0:
            if kpi.aggregation == "sum":
                val = _safe_float(num.sum())
            elif kpi.aggregation == "avg":
                val = _safe_float(num.mean())
            elif kpi.aggregation == "min":
                val = _safe_float(num.min())
            elif kpi.aggregation == "max":
                val = _safe_float(num.max())

    return KPIResultItem(
        name=kpi.name,
        column=kpi.column,
        aggregation=kpi.aggregation,
        value=val,
        row_count_evaluated=row_count,
    )


class BIAnalyticsService:
    """Executes deterministic BI analytics on tenant-authorized datasets."""

    def _load_dataframe(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        settings: Optional[BackendSettings] = None,
    ) -> tuple[Dataset, pd.DataFrame, uuid.UUID]:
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
            raise InvalidInputError(
                f"Dataset is not ready for analytics (status='{ds.processing_status}')."
            )

        key = ds.normalized_storage_key or ds.storage_key
        if not key:
            raise InvalidInputError("Dataset has no stored data.")

        storage = get_object_storage(settings)
        raw_bytes = storage.get_bytes(key)
        df = pd.read_csv(io.BytesIO(raw_bytes))
        return ds, df, ctx.organization.id

    def _record_usage(
        self,
        db: Session,
        *,
        org_id: uuid.UUID,
        ws_id: uuid.UUID,
        user_id: uuid.UUID,
        operation: str,
        dataset_id: uuid.UUID,
    ) -> None:
        db.add(
            UsageRecord(
                organization_id=org_id,
                workspace_id=ws_id,
                user_id=user_id,
                event_type="bi_analytics",
                metadata_json={"operation": operation, "dataset_id": str(dataset_id)},
            )
        )
        db.flush()

    def compute_kpis(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: KPIRequest,
        settings: Optional[BackendSettings] = None,
    ) -> KPIResponse:
        _, df, org_id = self._load_dataframe(db, actor, workspace_id, dataset_id, settings)
        results = [_compute_single_kpi(df, k) for k in payload.kpis]
        self._record_usage(
            db, org_id=org_id, ws_id=workspace_id, user_id=actor.id, operation="kpis", dataset_id=dataset_id
        )
        return KPIResponse(dataset_id=dataset_id, results=results)

    def compute_descriptive_stats(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        settings: Optional[BackendSettings] = None,
    ) -> DescriptiveStatsResponse:
        _, df, org_id = self._load_dataframe(db, actor, workspace_id, dataset_id, settings)
        numeric_cols: List[NumericColumnStats] = []
        cat_cols: List[CategoricalColumnStats] = []

        for col in df.columns:
            series = df[col]
            null_count = int(series.isna().sum())
            if pd.api.types.is_numeric_dtype(series):
                clean = series.dropna()
                numeric_cols.append(
                    NumericColumnStats(
                        column=str(col),
                        count=int(len(clean)),
                        null_count=null_count,
                        mean=_safe_float(clean.mean()) if len(clean) else None,
                        std=_safe_float(clean.std(ddof=1)) if len(clean) > 1 else None,
                        min=_safe_float(clean.min()) if len(clean) else None,
                        q25=_safe_float(clean.quantile(0.25)) if len(clean) else None,
                        median=_safe_float(clean.median()) if len(clean) else None,
                        q75=_safe_float(clean.quantile(0.75)) if len(clean) else None,
                        max=_safe_float(clean.max()) if len(clean) else None,
                    )
                )
            else:
                clean = series.dropna().astype(str)
                vc = clean.value_counts().head(5)
                cat_cols.append(
                    CategoricalColumnStats(
                        column=str(col),
                        count=int(len(clean)),
                        null_count=null_count,
                        unique_count=int(clean.nunique()),
                        top_values=[{"value": str(k), "count": int(v)} for k, v in vc.items()],
                    )
                )

        self._record_usage(
            db, org_id=org_id, ws_id=workspace_id, user_id=actor.id, operation="summary", dataset_id=dataset_id
        )
        return DescriptiveStatsResponse(
            dataset_id=dataset_id,
            row_count=int(len(df)),
            column_count=int(len(df.columns)),
            numeric_columns=numeric_cols,
            categorical_columns=cat_cols,
        )

    def compute_trend(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: TrendRequest,
        settings: Optional[BackendSettings] = None,
    ) -> TrendResponse:
        _, df, org_id = self._load_dataframe(db, actor, workspace_id, dataset_id, settings)
        _require_columns(df, [payload.date_column, payload.value_column])

        work = df[[payload.date_column, payload.value_column]].copy()
        raw_dates = work[payload.date_column].astype(str).str.strip()
        sample = raw_dates.dropna().head(5).tolist()
        use_dayfirst = any(
            len(s) >= 10 and s[2] in ("-", "/") and s[5] in ("-", "/") and s[:2].isdigit()
            for s in sample
        )
        work[payload.date_column] = pd.to_datetime(
            work[payload.date_column],
            dayfirst=use_dayfirst,
            format="mixed" if use_dayfirst else None,
            errors="coerce",
        )
        work = work.dropna(subset=[payload.date_column]).sort_values(payload.date_column)
        if work.empty:
            raise InvalidInputError(f"Column '{payload.date_column}' contains no valid dates.")

        max_date = work[payload.date_column].max()

        if payload.aggregation != "count":
            work[payload.value_column] = pd.to_numeric(work[payload.value_column], errors="coerce")

        freq_map = {"D": "D", "W": "W", "M": "ME", "Q": "QE", "Y": "YE"}
        pandas_freq = freq_map[payload.frequency]
        grouped = work.set_index(payload.date_column)[payload.value_column].resample(pandas_freq)

        agg_map = {
            "sum": grouped.sum(),
            "avg": grouped.mean(),
            "count": grouped.count(),
            "min": grouped.min(),
            "max": grouped.max(),
        }
        series = agg_map[payload.aggregation].dropna()

        points: List[TrendPoint] = []
        prev_val: Optional[float] = None
        for idx, raw_val in series.items():
            val = _safe_float(raw_val)
            delta = _safe_float(val - prev_val) if (val is not None and prev_val is not None) else None
            pct = (
                _safe_float(((val - prev_val) / abs(prev_val)) * 100.0)
                if (val is not None and prev_val not in (None, 0.0))
                else None
            )
            clamped_dt = min(idx, max_date)
            points.append(
                TrendPoint(
                    period=clamped_dt.strftime("%Y-%m-%d"),
                    value=val,
                    change_from_previous=delta,
                    pct_change_from_previous=pct,
                )
            )
            if val is not None:
                prev_val = val

        self._record_usage(
            db, org_id=org_id, ws_id=workspace_id, user_id=actor.id, operation="trend", dataset_id=dataset_id
        )
        return TrendResponse(
            dataset_id=dataset_id,
            date_column=payload.date_column,
            value_column=payload.value_column,
            aggregation=payload.aggregation,
            frequency=payload.frequency,
            points=points,
            chart_data={
                "type": "line",
                "x": [p.period for p in points],
                "y": [p.value for p in points],
            },
        )

    def compute_aggregation(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: AggregationRequest,
        settings: Optional[BackendSettings] = None,
    ) -> AggregationResponse:
        _, df, org_id = self._load_dataframe(db, actor, workspace_id, dataset_id, settings)
        _require_columns(df, payload.group_by + [m.column for m in payload.metrics])

        rows: List[Dict[str, Any]] = []
        for group_vals, group_df in df.groupby(payload.group_by, dropna=False):
            if not isinstance(group_vals, tuple):
                group_vals = (group_vals,)
            row: Dict[str, Any] = {
                col: (None if pd.isna(val) else val)
                for col, val in zip(payload.group_by, group_vals)
            }
            for m in payload.metrics:
                row[m.name] = _compute_single_kpi(group_df, m).value
            rows.append(row)

        sort_col = payload.sort_by or payload.metrics[0].name
        if rows and sort_col in rows[0]:
            rows.sort(
                key=lambda r: (r.get(sort_col) is None, r.get(sort_col) or 0),
                reverse=payload.descending,
            )
        rows = rows[: payload.limit]

        self._record_usage(
            db, org_id=org_id, ws_id=workspace_id, user_id=actor.id, operation="aggregate", dataset_id=dataset_id
        )
        return AggregationResponse(
            dataset_id=dataset_id,
            group_by=payload.group_by,
            rows=rows,
            chart_data={
                "type": "bar",
                "labels": [" | ".join(str(r[g]) for g in payload.group_by) for r in rows],
                "series": {m.name: [r[m.name] for r in rows] for m in payload.metrics},
            },
        )

    def compute_correlation(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        payload: CorrelationRequest,
        settings: Optional[BackendSettings] = None,
    ) -> CorrelationResponse:
        _, df, org_id = self._load_dataframe(db, actor, workspace_id, dataset_id, settings)
        if payload.columns:
            _require_columns(df, payload.columns)
            num_df = df[payload.columns].apply(pd.to_numeric, errors="coerce")
        else:
            num_df = df.select_dtypes(include="number")

        cols = [str(c) for c in num_df.columns]
        if len(cols) < 2:
            raise InvalidInputError("At least 2 numeric columns are required for correlation analysis.")

        corr_df = num_df.corr(method=payload.method)
        matrix: Dict[str, Dict[str, Optional[float]]] = {
            str(r): {str(c): _safe_float(corr_df.loc[r, c]) for c in cols}
            for r in cols
        }

        pairs: List[CorrelationPair] = []
        for i, c1 in enumerate(cols):
            for c2 in cols[i + 1 :]:
                val = matrix[c1][c2]
                if val is not None:
                    pairs.append(CorrelationPair(column_a=c1, column_b=c2, correlation=val))
        pairs.sort(key=lambda p: abs(p.correlation), reverse=True)

        self._record_usage(
            db, org_id=org_id, ws_id=workspace_id, user_id=actor.id, operation="correlations", dataset_id=dataset_id
        )
        return CorrelationResponse(
            dataset_id=dataset_id,
            method=payload.method,
            columns=cols,
            matrix=matrix,
            top_pairs=pairs[:10],
        )

    def answer_dataset_question(
        self,
        db: Session,
        actor: User,
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        question: str,
        settings: Optional[BackendSettings] = None,
    ) -> DatasetQuestionResponse:
        ds, df, org_id = self._load_dataframe(db, actor, workspace_id, dataset_id, settings)
        q_lower = question.lower()

        matched_cols = [str(c) for c in df.columns if str(c).lower() in q_lower]
        numeric_cols = [str(c) for c in df.select_dtypes(include="number").columns]
        target_num = next((c for c in matched_cols if c in numeric_cols), numeric_cols[0] if numeric_cols else None)

        agg = "sum"
        if any(w in q_lower for w in ("average", "mean", "avg")):
            agg = "avg"
        elif any(w in q_lower for w in ("minimum", "min", "lowest")):
            agg = "min"
        elif any(w in q_lower for w in ("maximum", "max", "highest")):
            agg = "max"
        elif any(w in q_lower for w in ("count", "how many")):
            agg = "count"

        group_col = next((c for c in matched_cols if c != target_num), None)

        if target_num and group_col:
            agg_res = self.compute_aggregation(
                db,
                actor,
                workspace_id,
                dataset_id,
                AggregationRequest(
                    group_by=[group_col],
                    metrics=[KPIDefinition(name=f"{agg}_{target_num}", column=target_num, aggregation=agg)],  # type: ignore[arg-type]
                ),
                settings=settings,
            )
            top = agg_res.rows[0] if agg_res.rows else {}
            answer = (
                f"Computed {agg} of '{target_num}' grouped by '{group_col}' across {len(df)} rows "
                f"in '{ds.name}'. Top group: {top}."
            )
            return DatasetQuestionResponse(
                dataset_id=dataset_id,
                question=question,
                answer=answer,
                evidence={
                    "dataset_name": ds.name,
                    "row_count": int(len(df)),
                    "columns_used": [group_col, target_num],
                    "operation": f"groupby({group_col}).{agg}({target_num})",
                },
                structured_output={"rows": agg_res.rows, "chart_data": agg_res.chart_data},
            )

        if target_num:
            kpi = _compute_single_kpi(
                df, KPIDefinition(name=f"{agg}_{target_num}", column=target_num, aggregation=agg)  # type: ignore[arg-type]
            )
            answer = f"The {agg} of '{target_num}' in '{ds.name}' ({kpi.row_count_evaluated} rows) is {kpi.value}."
            return DatasetQuestionResponse(
                dataset_id=dataset_id,
                question=question,
                answer=answer,
                evidence={
                    "dataset_name": ds.name,
                    "row_count": kpi.row_count_evaluated,
                    "columns_used": [target_num],
                    "operation": f"{agg}({target_num})",
                },
                structured_output={"kpi": kpi.model_dump()},
            )

        self._record_usage(
            db, org_id=org_id, ws_id=workspace_id, user_id=actor.id, operation="ask", dataset_id=dataset_id
        )
        return DatasetQuestionResponse(
            dataset_id=dataset_id,
            question=question,
            answer=f"Dataset '{ds.name}' has {len(df)} rows and columns {list(df.columns)}. Specify a numeric column for KPI or trend calculations.",
            evidence={"dataset_name": ds.name, "row_count": int(len(df)), "columns_used": list(df.columns)},
            structured_output={"columns": list(df.columns)},
        )
