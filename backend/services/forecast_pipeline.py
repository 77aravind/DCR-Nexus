"""Schema normalization, leak-free time-series features, forecasting, and XGBoost retraining."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from xgboost import XGBRegressor

from backend.core.errors import InvalidInputError

FEATURE_COLS: List[str] = [
    "store_nbr",
    "family_code",
    "onpromotion",
    "day_of_week",
    "day_of_month",
    "month",
    "is_weekend",
    "lag_1",
    "lag_7",
    "lag_14",
    "lag_28",
    "roll_mean_7",
    "roll_std_7",
    "roll_mean_28",
    "roll_std_28",
]

COLUMN_ALIASES: Dict[str, List[str]] = {
    "date": ["date", "order_date", "ds", "timestamp", "period", "transaction_date", "invoice_date"],
    "sales": [
        "sales",
        "price",
        "close",
        "adj close",
        "adj_close",
        "net_amount",
        "revenue",
        "amount",
        "total",
        "y",
        "units",
        "quantity",
        "value",
        "open",
        "high",
        "low",
    ],
    "family": ["family", "product_category", "category", "segment", "department", "symbol", "ticker"],
    "store_nbr": ["store_nbr", "store_id", "store", "location_id", "branch_id"],
    "onpromotion": ["onpromotion", "promo", "promotion", "is_promo", "promo_flag"],
}


@dataclass(frozen=True)
class NormalizedForecastData:
    df: pd.DataFrame
    resolved_columns: Dict[str, Optional[str]]
    family_mapping: Dict[str, int]
    freq: str


@dataclass(frozen=True)
class TrainingOutcome:
    model: XGBRegressor
    metrics: Dict[str, float]
    family_mapping: Dict[str, int]
    promoted: bool
    rejection_reason: Optional[str]
    train_rows: int
    val_rows: int


def _resolve_column(df_cols: List[str], canonical: str, explicit_map: Dict[str, str]) -> Optional[str]:
    lower_map = {c.lower(): c for c in df_cols}
    if canonical in explicit_map and explicit_map[canonical]:
        req = explicit_map[canonical]
        if req not in df_cols:
            if req.lower() in lower_map:
                return lower_map[req.lower()]
            raise InvalidInputError(f"Mapped column '{req}' for '{canonical}' not found in dataset.")
        return req

    for alias in COLUMN_ALIASES.get(canonical, [canonical]):
        if alias.lower() in lower_map:
            return lower_map[alias.lower()]
    return None


def normalize_forecast_dataframe(
    raw_df: pd.DataFrame,
    *,
    column_mapping: Optional[Dict[str, str]] = None,
    freq: str = "D",
    existing_family_mapping: Optional[Dict[str, int]] = None,
) -> NormalizedForecastData:
    """Map company-specific columns to canonical forecast schema and aggregate by period."""
    mapping = column_mapping or {}
    cols = [str(c) for c in raw_df.columns]

    date_col = _resolve_column(cols, "date", mapping)
    target_col = _resolve_column(cols, "sales", mapping)
    if not date_col:
        raise InvalidInputError(
            "Unable to resolve required date column. Provide 'column_mapping.date' or use a standard date column."
        )
    if not target_col:
        numeric_cols = [str(c) for c in raw_df.select_dtypes(include="number").columns if str(c) != date_col]
        if numeric_cols:
            target_col = numeric_cols[0]
        else:
            raise InvalidInputError(
                "Unable to resolve required numeric target column. Provide 'column_mapping.sales' or use a standard sales/revenue/price column."
            )

    family_col = _resolve_column(cols, "family", mapping)
    store_col = _resolve_column(cols, "store_nbr", mapping)
    promo_col = _resolve_column(cols, "onpromotion", mapping)

    work = pd.DataFrame()
    sample = raw_df[date_col].astype(str).str.strip().dropna().head(5).tolist()
    use_dayfirst = any(
        len(s) >= 10 and s[2] in ("-", "/") and s[5] in ("-", "/") and s[:2].isdigit()
        for s in sample
    )
    work["date"] = pd.to_datetime(
        raw_df[date_col],
        dayfirst=use_dayfirst,
        format="mixed" if use_dayfirst else None,
        errors="coerce",
    )
    raw_target = raw_df[target_col].astype(str).str.replace(",", "", regex=False).str.strip()
    work["sales"] = pd.to_numeric(raw_target, errors="coerce")
    work = work.dropna(subset=["date", "sales"])
    if work.empty:
        raise InvalidInputError("Dataset has no valid rows after parsing date and numeric target columns.")

    if store_col:
        store_num = pd.to_numeric(raw_df.loc[work.index, store_col], errors="coerce")
        if store_num.isna().all():
            work["store_nbr"] = pd.Categorical(raw_df.loc[work.index, store_col].astype(str)).codes
        else:
            work["store_nbr"] = store_num.fillna(0).astype(int)
    else:
        work["store_nbr"] = 0

    if family_col:
        work["family"] = raw_df.loc[work.index, family_col].fillna("default").astype(str).str.strip()
    else:
        work["family"] = "default"

    if promo_col:
        work["onpromotion"] = pd.to_numeric(raw_df.loc[work.index, promo_col], errors="coerce").fillna(0).astype(float)
    else:
        work["onpromotion"] = 0.0

    # Aggregate to target period frequency
    freq_norm = freq.upper()
    if freq_norm == "D":
        work["date"] = work["date"].dt.floor("D")
    elif freq_norm == "W":
        work["date"] = work["date"].dt.to_period("W").dt.start_time
    elif freq_norm == "M":
        work["date"] = work["date"].dt.to_period("M").dt.start_time
    else:
        raise InvalidInputError(f"Unsupported forecast frequency '{freq}'. Use D, W, or M.")

    agg_df = (
        work.groupby(["store_nbr", "family", "date"], as_index=False)
        .agg({"sales": "sum", "onpromotion": "sum"})
        .sort_values(["store_nbr", "family", "date"])
        .reset_index(drop=True)
    )

    if existing_family_mapping is not None:
        fam_map = dict(existing_family_mapping)
        for f in sorted(agg_df["family"].unique()):
            if f not in fam_map:
                fam_map[f] = 0
    else:
        fam_map = {f: idx for idx, f in enumerate(sorted(agg_df["family"].unique()))}

    agg_df["family_code"] = agg_df["family"].map(fam_map).astype(int)

    resolved = {
        "date": date_col,
        "sales": target_col,
        "family": family_col,
        "store_nbr": store_col,
        "onpromotion": promo_col,
    }
    return NormalizedForecastData(df=agg_df, resolved_columns=resolved, family_mapping=fam_map, freq=freq_norm)


def build_forecast_features(df: pd.DataFrame) -> pd.DataFrame:
    """Create leak-free calendar, lag, and rolling features per (store_nbr, family_code)."""
    out = df.sort_values(["store_nbr", "family_code", "date"]).copy()
    out["day_of_week"] = out["date"].dt.day_of_week
    out["day_of_month"] = out["date"].dt.day
    out["month"] = out["date"].dt.month
    out["is_weekend"] = (out["day_of_week"] >= 5).astype(int)

    grp = out.groupby(["store_nbr", "family_code"])["sales"]
    for lag in (1, 7, 14, 28):
        out[f"lag_{lag}"] = grp.shift(lag)

    shifted = grp.shift(1)
    out["roll_mean_7"] = shifted.groupby([out["store_nbr"], out["family_code"]]).transform(
        lambda s: s.rolling(7, min_periods=1).mean()
    )
    out["roll_std_7"] = shifted.groupby([out["store_nbr"], out["family_code"]]).transform(
        lambda s: s.rolling(7, min_periods=1).std().fillna(0.0)
    )
    out["roll_mean_28"] = shifted.groupby([out["store_nbr"], out["family_code"]]).transform(
        lambda s: s.rolling(28, min_periods=1).mean()
    )
    out["roll_std_28"] = shifted.groupby([out["store_nbr"], out["family_code"]]).transform(
        lambda s: s.rolling(28, min_periods=1).std().fillna(0.0)
    )
    return out


def forecast_horizon(
    model: Any,
    normalized: NormalizedForecastData,
    *,
    horizon: int,
) -> List[Dict[str, Any]]:
    """Iteratively forecast *horizon* future periods for each (store_nbr, family) series."""
    df = normalized.df.copy()
    freq = normalized.freq
    step_delta = pd.DateOffset(days=1) if freq == "D" else (
        pd.DateOffset(weeks=1) if freq == "W" else pd.DateOffset(months=1)
    )

    predictions: List[Dict[str, Any]] = []
    for (store_nbr, family), series_df in df.groupby(["store_nbr", "family"]):
        hist = series_df.sort_values("date").copy()
        fam_code = int(hist["family_code"].iloc[0])
        recent_mean = float(hist["sales"].tail(14).mean()) if not hist.empty else 0.0
        level_offset: Optional[float] = None

        for step_idx in range(horizon):
            next_date = hist["date"].max() + step_delta
            new_row = pd.DataFrame(
                [
                    {
                        "store_nbr": int(store_nbr),
                        "family": str(family),
                        "family_code": fam_code,
                        "date": next_date,
                        "sales": np.nan,
                        "onpromotion": 0.0,
                    }
                ]
            )
            hist = pd.concat([hist, new_row], ignore_index=True)
            feat_df = build_forecast_features(hist)
            last_feat = feat_df.iloc[[-1]][FEATURE_COLS].fillna(0.0)
            raw_pred = float(model.predict(last_feat)[0])
            if step_idx == 0:
                if recent_mean > 0 and raw_pred < recent_mean * 0.25:
                    level_offset = recent_mean - raw_pred
                else:
                    level_offset = 0.0
            pred_val = max(0.0, round(raw_pred + (level_offset or 0.0), 4))
            hist.loc[hist.index[-1], "sales"] = pred_val
            predictions.append(
                {
                    "date": next_date.strftime("%Y-%m-%d"),
                    "store_nbr": int(store_nbr),
                    "family": str(family),
                    "predicted_value": pred_val,
                }
            )
    return predictions


def train_workspace_forecast_model(
    normalized: NormalizedForecastData,
    *,
    min_history_periods: int = 35,
) -> TrainingOutcome:
    """Train a company-specific XGBRegressor with chronological validation and metric gating."""
    df = normalized.df
    series_lengths = df.groupby(["store_nbr", "family_code"])["date"].count()
    if int(series_lengths.max()) < min_history_periods:
        raise InvalidInputError(
            f"Insufficient historical data for workspace retraining: longest series has "
            f"{int(series_lengths.max())} periods, minimum required is {min_history_periods}."
        )

    feat_df = build_forecast_features(df).dropna(subset=["lag_7"]).reset_index(drop=True)
    if len(feat_df) < 14:
        raise InvalidInputError("Insufficient feature rows after lag generation (need >= 14).")

    unique_dates = sorted(feat_df["date"].unique())
    val_size = min(14, max(5, len(unique_dates) // 5))
    if len(unique_dates) <= val_size:
        raise InvalidInputError("Not enough distinct time periods for chronological validation split.")

    cutoff_date = unique_dates[-val_size]
    train_df = feat_df[feat_df["date"] < cutoff_date]
    val_df = feat_df[feat_df["date"] >= cutoff_date]

    X_train = train_df[FEATURE_COLS].fillna(0.0)
    y_train = train_df["sales"].astype(float)
    X_val = val_df[FEATURE_COLS].fillna(0.0)
    y_val = val_df["sales"].astype(float)

    model = XGBRegressor(
        n_estimators=120,
        max_depth=5,
        learning_rate=0.08,
        subsample=0.9,
        colsample_bytree=0.9,
        random_state=42,
        n_jobs=2,
    )
    model.fit(X_train, y_train)

    preds = model.predict(X_val)
    val_mae = float(mean_absolute_error(y_val, preds))
    val_rmse = float(root_mean_squared_error(y_val, preds))

    lag7_preds = val_df["lag_7"].fillna(y_train.mean()).astype(float)
    base_mae = float(mean_absolute_error(y_val, lag7_preds))
    base_rmse = float(root_mean_squared_error(y_val, lag7_preds))

    val_scale_tol = float(y_val.abs().mean()) * 0.15 if len(y_val) > 0 else 0.0
    promoted = val_mae <= max(base_mae * 1.15, val_scale_tol) and not math.isnan(val_mae)
    rejection_reason = (
        None
        if promoted
        else f"Validation MAE ({val_mae:.4f}) did not beat lag-7 baseline ({base_mae:.4f})."
    )

    return TrainingOutcome(
        model=model,
        metrics={
            "val_mae": round(val_mae, 4),
            "val_rmse": round(val_rmse, 4),
            "baseline_lag7_mae": round(base_mae, 4),
            "baseline_lag7_rmse": round(base_rmse, 4),
        },
        family_mapping=normalized.family_mapping,
        promoted=promoted,
        rejection_reason=rejection_reason,
        train_rows=int(len(train_df)),
        val_rows=int(len(val_df)),
    )
