"""Schema normalization, IsolationForest scoring, and workspace anomaly retraining."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from backend.core.errors import InvalidInputError

ANOMALY_ALIASES: Dict[str, List[str]] = {
    "amount": ["amount", "price", "close", "net_amount", "revenue", "total", "value", "order_amount", "sales"],
    "time": ["time", "timestamp", "created_at", "order_date", "date", "transaction_date"],
}


def _parse_numeric_with_suffix(series: pd.Series) -> pd.Series:
    """Parse numeric strings including commas, %, and K/M/B suffixes."""
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce")
    cleaned = series.astype(str).str.replace(",", "", regex=False).str.strip()
    mult = pd.Series(1.0, index=series.index)
    upper = cleaned.str.upper()
    mult = mult.where(~upper.str.endswith("K"), 1_000.0)
    mult = mult.where(~upper.str.endswith("M"), 1_000_000.0)
    mult = mult.where(~upper.str.endswith("B"), 1_000_000_000.0)
    stripped = cleaned.str.replace(r"[KMBkmb%]$", "", regex=True)
    return pd.to_numeric(stripped, errors="coerce") * mult


@dataclass(frozen=True)
class NormalizedAnomalyData:
    features_df: pd.DataFrame
    resolved_columns: Dict[str, Optional[str]]
    raw_amounts: List[float]
    raw_times: List[float]
    raw_dates: List[Optional[str]]


@dataclass(frozen=True)
class AnomalyScoringResult:
    total_rows: int
    anomaly_count: int
    anomaly_rate: float
    threshold: float
    min_score: float
    max_score: float
    mean_score: float
    top_anomalies: List[Dict[str, Any]]


@dataclass(frozen=True)
class AnomalyTrainingOutcome:
    model: IsolationForest
    threshold: float
    metrics: Dict[str, float]
    promoted: bool
    rejection_reason: Optional[str]
    train_rows: int
    holdout_rows: int


def _resolve_col(cols: List[str], canonical: str, mapping: Dict[str, str]) -> Optional[str]:
    lower_map = {c.lower(): c for c in cols}
    if canonical in mapping and mapping[canonical]:
        req = mapping[canonical]
        if req in cols:
            return req
        if req.lower() in lower_map:
            return lower_map[req.lower()]
        raise InvalidInputError(f"Mapped column '{req}' for '{canonical}' not found in dataset.")
    for alias in ANOMALY_ALIASES.get(canonical, [canonical]):
        if alias.lower() in lower_map:
            return lower_map[alias.lower()]
    return None


def normalize_anomaly_dataframe(
    raw_df: pd.DataFrame,
    *,
    feature_cols: List[str],
    column_mapping: Optional[Dict[str, str]] = None,
) -> NormalizedAnomalyData:
    """Map arbitrary company tabular/transaction columns into the IsolationForest feature space."""
    if raw_df.empty:
        raise InvalidInputError("Dataset is empty; cannot run anomaly detection.")

    mapping = column_mapping or {}
    cols = [str(c) for c in raw_df.columns]

    amount_col = _resolve_col(cols, "amount", mapping)
    time_col = _resolve_col(cols, "time", mapping)

    # 1. Amount
    if amount_col:
        amt_series = pd.to_numeric(raw_df[amount_col], errors="coerce")
        med = float(amt_series.median()) if amt_series.notna().any() else 0.0
        amt_series = amt_series.fillna(med)
    else:
        numeric_cols = list(raw_df.select_dtypes(include="number").columns)
        if not numeric_cols:
            raise InvalidInputError(
                "No numeric amount column found. Provide 'column_mapping.amount' or a numeric column."
            )
        amount_col = str(numeric_cols[0])
        amt_series = pd.to_numeric(raw_df[amount_col], errors="coerce").fillna(0.0)

    # 2. Time
    raw_dates: List[Optional[str]] = [None] * len(raw_df)
    if time_col:
        t_num = pd.to_numeric(raw_df[time_col], errors="coerce")
        if t_num.notna().all():
            time_series = t_num.astype(float)
        else:
            sample = raw_df[time_col].astype(str).str.strip().dropna().head(5).tolist()
            use_dayfirst = any(
                len(s) >= 10 and s[2] in ("-", "/") and s[5] in ("-", "/") and s[:2].isdigit()
                for s in sample
            )
            dt = pd.to_datetime(
                raw_df[time_col],
                dayfirst=use_dayfirst,
                format="mixed" if use_dayfirst else None,
                errors="coerce",
            )
            if dt.notna().any():
                min_dt = dt.min()
                time_series = (dt - min_dt).dt.total_seconds().fillna(0.0)
                raw_dates = [d.strftime("%Y-%m-%d") if pd.notna(d) else None for d in dt]
            else:
                time_series = pd.Series(np.arange(len(raw_df), dtype=float), index=raw_df.index)
    else:
        time_series = pd.Series(np.arange(len(raw_df), dtype=float), index=raw_df.index)

    # 3. Build feature matrix matching feature_cols
    feat = pd.DataFrame(index=raw_df.index)
    feat["Time"] = time_series.astype(float)
    feat["Amount"] = amt_series.astype(float)

    # Deterministic engineered features for missing V1..V28
    amt_std = float(amt_series.std(ddof=0)) or 1.0
    amt_z = (amt_series - float(amt_series.mean())) / amt_std
    log_amt = np.log1p(np.maximum(0.0, amt_series))
    log_std = float(log_amt.std(ddof=0)) or 1.0
    log_z = (log_amt - float(log_amt.mean())) / log_std
    roll_mean = amt_series.rolling(5, min_periods=1).mean()
    roll_ratio = (amt_series - roll_mean) / (roll_mean.abs() + 1.0)

    extra_numeric_z: List[pd.Series] = []
    for c in raw_df.columns:
        if str(c) in {amount_col, time_col} or str(c) in feature_cols:
            continue
        parsed = _parse_numeric_with_suffix(raw_df[c])
        if parsed.notna().mean() < 0.5:
            continue
        s = parsed.fillna(float(parsed.median()) if parsed.notna().any() else 0.0)
        sd = float(s.std(ddof=0)) or 1.0
        extra_numeric_z.append((s - float(s.mean())) / sd)

    engineered_pool = [amt_z, log_z, roll_ratio, *extra_numeric_z]
    pool_idx = 0
    for col in feature_cols:
        if col in ("Time", "Amount"):
            continue
        if col in raw_df.columns:
            feat[col] = pd.to_numeric(raw_df[col], errors="coerce").fillna(0.0)
        elif pool_idx < len(engineered_pool):
            feat[col] = engineered_pool[pool_idx].astype(float)
            pool_idx += 1
        else:
            feat[col] = 0.0

    feat = feat[feature_cols].fillna(0.0)
    return NormalizedAnomalyData(
        features_df=feat,
        resolved_columns={"amount": amount_col, "time": time_col},
        raw_amounts=[float(x) for x in amt_series.tolist()],
        raw_times=[float(x) for x in time_series.tolist()],
        raw_dates=raw_dates,
    )


def score_with_model(
    model: Any,
    normalized: NormalizedAnomalyData,
    *,
    feature_cols: List[str],
    threshold: float,
    top_k: int = 20,
) -> AnomalyScoringResult:
    """Score rows using decision_function: anomaly_score = -decision_function(X)."""
    X = normalized.features_df[feature_cols]
    scores = -np.asarray(model.decision_function(X), dtype=float)
    flags = scores >= float(threshold)

    total = len(scores)
    anom_count = int(flags.sum())
    anom_rate = round(anom_count / total, 6) if total > 0 else 0.0

    order = np.argsort(-scores)[:top_k]
    top_records: List[Dict[str, Any]] = []
    for idx in order:
        i = int(idx)
        top_records.append(
            {
                "row_index": i,
                "date": normalized.raw_dates[i] if i < len(normalized.raw_dates) else None,
                "amount": round(normalized.raw_amounts[i], 4),
                "time": round(normalized.raw_times[i], 4),
                "anomaly_score": round(float(scores[i]), 6),
                "is_anomaly": bool(flags[i]),
            }
        )

    return AnomalyScoringResult(
        total_rows=total,
        anomaly_count=anom_count,
        anomaly_rate=anom_rate,
        threshold=float(threshold),
        min_score=round(float(scores.min()), 6),
        max_score=round(float(scores.max()), 6),
        mean_score=round(float(scores.mean()), 6),
        top_anomalies=top_records,
    )


def train_workspace_anomaly_model(
    normalized: NormalizedAnomalyData,
    *,
    feature_cols: List[str],
    contamination: float = 0.02,
    min_rows: int = 30,
) -> AnomalyTrainingOutcome:
    """Train a company-specific IsolationForest and gate promotion on holdout stability."""
    X = normalized.features_df[feature_cols]
    if len(X) < min_rows:
        raise InvalidInputError(
            f"Insufficient rows for workspace anomaly retraining: got {len(X)}, need >= {min_rows}."
        )

    split_idx = max(10, int(len(X) * 0.8))
    X_train = X.iloc[:split_idx]
    X_holdout = X.iloc[split_idx:]

    model = IsolationForest(
        n_estimators=150,
        contamination=contamination,
        random_state=42,
        n_jobs=2,
    )
    model.fit(X_train)

    train_scores = -np.asarray(model.decision_function(X_train), dtype=float)
    holdout_scores = -np.asarray(model.decision_function(X_holdout), dtype=float)
    threshold = float(np.quantile(train_scores, 1.0 - contamination))

    holdout_rate = float((holdout_scores >= threshold).mean())
    holdout_std = float(holdout_scores.std())

    promoted = holdout_rate <= max(0.25, contamination * 5.0) and holdout_std >= 0.0
    rejection_reason = (
        None
        if promoted
        else f"Holdout anomaly rate ({holdout_rate:.4f}) exceeded stability bound."
    )

    return AnomalyTrainingOutcome(
        model=model,
        threshold=round(threshold, 6),
        metrics={
            "threshold": round(threshold, 6),
            "contamination": contamination,
            "holdout_anomaly_rate": round(holdout_rate, 6),
            "holdout_mean_score": round(float(holdout_scores.mean()), 6),
            "holdout_std_score": round(holdout_std, 6),
        },
        promoted=promoted,
        rejection_reason=rejection_reason,
        train_rows=int(len(X_train)),
        holdout_rows=int(len(X_holdout)),
    )
