"""Schema normalization, HistGradientBoosting scoring, and workspace classification retraining."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OrdinalEncoder

from backend.core.errors import InvalidInputError

_ID_OR_TARGET_COLS = {"customerid", "customer_id", "id", "churn", "target", "label", "is_churn", "outcome"}

CLASSIFICATION_ALIASES: Dict[str, List[str]] = {
    "tenure": ["tenure", "tenure_months", "duration", "age", "recency", "months_active"],
    "MonthlyCharges": ["monthlycharges", "monthly_charges", "monthly_amount", "mrr", "net_amount", "order_amount", "amount"],
    "TotalCharges": ["totalcharges", "total_charges", "total_amount", "total", "revenue", "ltv"],
    "SeniorCitizen": ["seniorcitizen", "senior_citizen", "is_senior"],
    "Contract": ["contract", "plan", "subscription_plan", "tier"],
    "PaymentMethod": ["paymentmethod", "payment_method", "payment_type"],
    "InternetService": ["internetservice", "internet_service", "category", "product_category", "segment"],
}

TARGET_ALIASES: List[str] = ["target", "churn", "label", "is_churn", "outcome", "y"]


@dataclass(frozen=True)
class NormalizedClassificationData:
    features_df: pd.DataFrame
    resolved_columns: Dict[str, Optional[str]]


@dataclass(frozen=True)
class ClassificationScoringResult:
    total_rows: int
    positive_count: int
    positive_rate: float
    mean_probability: float
    max_probability: float
    threshold: float
    positive_label: int
    top_predictions: List[Dict[str, Any]]


@dataclass(frozen=True)
class ClassificationTrainingOutcome:
    model: Pipeline
    feature_cols: List[str]
    num_cols: List[str]
    cat_cols: List[str]
    target_col: str
    threshold: float
    metrics: Dict[str, float]
    promoted: bool
    rejection_reason: Optional[str]
    train_rows: int
    val_rows: int


def normalize_classification_dataframe(
    raw_df: pd.DataFrame,
    *,
    feature_cols: List[str],
    num_cols: List[str],
    cat_cols: List[str],
    column_mapping: Optional[Dict[str, str]] = None,
) -> NormalizedClassificationData:
    """Map company dataset columns onto expected classifier feature_cols safely."""
    if raw_df.empty:
        raise InvalidInputError("Dataset is empty; cannot run classification.")

    mapping = column_mapping or {}
    cols = [str(c) for c in raw_df.columns]
    lower_map = {c.lower(): c for c in cols}
    num_set = set(num_cols)
    cat_set = set(cat_cols)

    out = pd.DataFrame(index=raw_df.index)
    resolved: Dict[str, Optional[str]] = {}

    for target_feat in feature_cols:
        src_col: Optional[str] = None
        if target_feat in mapping and mapping[target_feat]:
            req = mapping[target_feat]
            if req in cols:
                src_col = req
            elif req.lower() in lower_map:
                src_col = lower_map[req.lower()]
            else:
                raise InvalidInputError(f"Mapped column '{req}' for '{target_feat}' not found in dataset.")
        elif target_feat in cols:
            src_col = target_feat
        elif target_feat.lower() in lower_map:
            src_col = lower_map[target_feat.lower()]
        else:
            for alias in CLASSIFICATION_ALIASES.get(target_feat, []):
                if alias.lower() in lower_map:
                    src_col = lower_map[alias.lower()]
                    break

        resolved[target_feat] = src_col
        if src_col is not None:
            if target_feat in num_set:
                out[target_feat] = pd.to_numeric(raw_df[src_col], errors="coerce")
            else:
                out[target_feat] = raw_df[src_col].fillna("missing").astype(str)
        else:
            if target_feat in num_set:
                out[target_feat] = np.nan
            elif target_feat in cat_set:
                out[target_feat] = "missing"
            else:
                out[target_feat] = np.nan

    return NormalizedClassificationData(features_df=out[feature_cols], resolved_columns=resolved)


def score_with_classifier(
    model: Any,
    normalized: NormalizedClassificationData,
    *,
    feature_cols: List[str],
    threshold: float,
    positive_label: int = 1,
    top_k: int = 20,
) -> ClassificationScoringResult:
    """Compute per-row probabilities and thresholded binary predictions."""
    X = normalized.features_df[feature_cols]
    probs = np.asarray(model.predict_proba(X)[:, 1], dtype=float)
    preds = (probs >= float(threshold)).astype(int)

    total = len(probs)
    pos_count = int(preds.sum())
    pos_rate = round(pos_count / total, 6) if total > 0 else 0.0

    order = np.argsort(-probs)[:top_k]
    top_records: List[Dict[str, Any]] = []
    for idx in order:
        i = int(idx)
        top_records.append(
            {
                "row_index": i,
                "probability": round(float(probs[i]), 6),
                "predicted_label": int(positive_label if preds[i] == 1 else 0),
            }
        )

    return ClassificationScoringResult(
        total_rows=total,
        positive_count=pos_count,
        positive_rate=pos_rate,
        mean_probability=round(float(probs.mean()), 6),
        max_probability=round(float(probs.max()), 6),
        threshold=float(threshold),
        positive_label=positive_label,
        top_predictions=top_records,
    )


def _coerce_binary_target(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series):
        return (pd.to_numeric(series, errors="coerce").fillna(0) > 0).astype(int)
    s = series.astype(str).str.strip().str.lower()
    return s.isin({"1", "true", "yes", "y", "churn", "positive"}).astype(int)


def train_workspace_classifier(
    raw_df: pd.DataFrame,
    *,
    target_col: Optional[str] = None,
    min_rows: int = 30,
) -> ClassificationTrainingOutcome:
    """Train a workspace-specific HistGradientBoostingClassifier with threshold tuning."""
    if len(raw_df) < min_rows:
        raise InvalidInputError(
            f"Insufficient rows for workspace classification retraining: got {len(raw_df)}, need >= {min_rows}."
        )

    cols = [str(c) for c in raw_df.columns]
    lower_map = {c.lower(): c for c in cols}
    resolved_target: Optional[str] = None
    if target_col:
        if target_col in cols:
            resolved_target = target_col
        elif target_col.lower() in lower_map:
            resolved_target = lower_map[target_col.lower()]
        else:
            raise InvalidInputError(f"Target column '{target_col}' not found in dataset.")
    else:
        for alias in TARGET_ALIASES:
            if alias in lower_map:
                resolved_target = lower_map[alias]
                break
    if resolved_target is None:
        raise InvalidInputError(
            "No binary target column found. Provide 'target_col' or include a column named target/churn/label."
        )

    y = _coerce_binary_target(raw_df[resolved_target])
    if y.nunique() < 2:
        raise InvalidInputError("Target column must contain at least two classes (0 and 1) for training.")

    feature_cols = [
        c for c in cols if c != resolved_target and c.lower() not in _ID_OR_TARGET_COLS
    ]
    if not feature_cols:
        raise InvalidInputError("No feature columns available after excluding target/ID columns.")

    X = raw_df[feature_cols].copy()
    num_cols = [c for c in feature_cols if pd.api.types.is_numeric_dtype(X[c])]
    cat_cols = [c for c in feature_cols if c not in num_cols]
    for c in cat_cols:
        X[c] = X[c].fillna("missing").astype(str)

    stratify_arg = y if int(y.value_counts().min()) >= 2 else None
    X_train, X_val, y_train, y_val = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=stratify_arg
    )

    preprocessor = ColumnTransformer(
        transformers=[
            ("num", SimpleImputer(strategy="median"), num_cols),
            (
                "cat",
                Pipeline(
                    steps=[
                        ("imp", SimpleImputer(strategy="constant", fill_value="missing")),
                        (
                            "enc",
                            OrdinalEncoder(
                                handle_unknown="use_encoded_value",
                                unknown_value=-1,
                                encoded_missing_value=-1,
                            ),
                        ),
                    ]
                ),
                cat_cols,
            ),
        ],
        remainder="drop",
    )

    clf = Pipeline(
        steps=[
            ("prep", preprocessor),
            ("clf", HistGradientBoostingClassifier(max_iter=120, random_state=42)),
        ]
    )
    clf.fit(X_train, y_train)

    val_probs = np.asarray(clf.predict_proba(X_val)[:, 1], dtype=float)
    best_thresh = 0.5
    best_f1 = -1.0
    for th in np.linspace(0.15, 0.85, 29):
        score = float(f1_score(y_val, (val_probs >= th).astype(int), zero_division=0))
        if score > best_f1:
            best_f1 = score
            best_thresh = float(round(th, 4))

    val_preds = (val_probs >= best_thresh).astype(int)
    auc = float(roc_auc_score(y_val, val_probs)) if y_val.nunique() == 2 else 0.5
    prec = float(precision_score(y_val, val_preds, zero_division=0))
    rec = float(recall_score(y_val, val_preds, zero_division=0))

    promoted = auc >= 0.5
    rejection_reason = None if promoted else f"Validation ROC AUC ({auc:.4f}) below 0.50."

    return ClassificationTrainingOutcome(
        model=clf,
        feature_cols=feature_cols,
        num_cols=num_cols,
        cat_cols=cat_cols,
        target_col=resolved_target,
        threshold=best_thresh,
        metrics={
            "roc_auc": round(auc, 6),
            "tuned_f1": round(best_f1, 6),
            "tuned_precision": round(prec, 6),
            "tuned_recall": round(rec, 6),
            "threshold": best_thresh,
        },
        promoted=promoted,
        rejection_reason=rejection_reason,
        train_rows=int(len(X_train)),
        val_rows=int(len(X_val)),
    )
