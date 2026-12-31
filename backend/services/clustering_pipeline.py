"""Schema normalization, KMeans clustering/segmentation, and workspace retraining."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.metrics import silhouette_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from backend.core.errors import InvalidInputError

_ID_COLS = {"customerid", "customer_id", "id", "user_id"}

CLUSTERING_ALIASES: Dict[str, List[str]] = {
    "Age": ["age", "customer_age", "tenure", "tenure_months", "recency"],
    "Purchase Amount (USD)": [
        "purchase amount (usd)",
        "purchase_amount",
        "amount",
        "net_amount",
        "order_amount",
        "total",
        "revenue",
        "sales",
    ],
    "Review Rating": ["review rating", "review_rating", "rating", "score", "csat"],
    "Previous Purchases": [
        "previous purchases",
        "previous_purchases",
        "previous_orders",
        "order_count",
        "purchases",
        "frequency",
    ],
    "Category": ["category", "product_category", "family", "segment", "department"],
    "Subscription Status": ["subscription status", "subscription_status", "plan", "status", "tier"],
    "Discount Applied": ["discount applied", "discount_applied", "promo", "onpromotion", "has_discount"],
}


@dataclass(frozen=True)
class NormalizedClusteringData:
    features_df: pd.DataFrame
    resolved_columns: Dict[str, Optional[str]]


@dataclass(frozen=True)
class ClusteringAssignmentResult:
    total_rows: int
    n_clusters: int
    clusters: List[Dict[str, Any]]
    assignments: List[Dict[str, Any]]
    reference_profiles: Dict[str, Any]


@dataclass(frozen=True)
class ClusteringTrainingOutcome:
    model: Pipeline
    feature_cols: List[str]
    num_cols: List[str]
    cat_cols: List[str]
    n_clusters: int
    metrics: Dict[str, float]
    cluster_profiles: Dict[str, Any]
    promoted: bool
    rejection_reason: Optional[str]
    train_rows: int


def normalize_clustering_dataframe(
    raw_df: pd.DataFrame,
    *,
    feature_cols: List[str],
    num_cols: List[str],
    cat_cols: List[str],
    column_mapping: Optional[Dict[str, str]] = None,
) -> NormalizedClusteringData:
    """Map arbitrary company dataset columns onto expected clustering feature_cols safely."""
    if raw_df.empty:
        raise InvalidInputError("Dataset is empty; cannot run clustering/segmentation.")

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
            for alias in CLUSTERING_ALIASES.get(target_feat, []):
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

    return NormalizedClusteringData(features_df=out[feature_cols], resolved_columns=resolved)


def assign_clusters(
    model: Any,
    normalized: NormalizedClusteringData,
    *,
    feature_cols: List[str],
    n_clusters: int,
    reference_profiles: Optional[Dict[str, Any]] = None,
    top_k: int = 50,
) -> ClusteringAssignmentResult:
    """Assign cluster_id per row and compute segment counts, shares, and profiles."""
    X = normalized.features_df[feature_cols]
    cluster_ids = np.asarray(model.predict(X), dtype=int)
    total = len(cluster_ids)

    work = X.copy()
    work["cluster_id"] = cluster_ids
    num_cols = [c for c in feature_cols if pd.api.types.is_numeric_dtype(work[c])]

    clusters_summary: List[Dict[str, Any]] = []
    for cid in sorted(set(cluster_ids.tolist())):
        sub = work[work["cluster_id"] == cid]
        cnt = int(len(sub))
        num_means = {
            c: round(float(sub[c].mean()), 4)
            for c in num_cols
            if sub[c].notna().any()
        }
        clusters_summary.append(
            {
                "cluster_id": int(cid),
                "count": cnt,
                "share": round(cnt / total, 6) if total > 0 else 0.0,
                "numeric_means": num_means,
            }
        )

    assignments = [
        {"row_index": int(i), "cluster_id": int(cluster_ids[i])}
        for i in range(min(top_k, total))
    ]

    return ClusteringAssignmentResult(
        total_rows=total,
        n_clusters=n_clusters,
        clusters=clusters_summary,
        assignments=assignments,
        reference_profiles=dict(reference_profiles or {}),
    )


def train_workspace_cluster_model(
    raw_df: pd.DataFrame,
    *,
    n_clusters: Optional[int] = None,
    min_rows: int = 20,
) -> ClusteringTrainingOutcome:
    """Train a workspace-specific KMeans pipeline, selecting k via silhouette_score."""
    if len(raw_df) < min_rows:
        raise InvalidInputError(
            f"Insufficient rows for workspace clustering retraining: got {len(raw_df)}, need >= {min_rows}."
        )

    cols = [str(c) for c in raw_df.columns]
    feature_cols = [c for c in cols if c.lower() not in _ID_COLS]
    if not feature_cols:
        raise InvalidInputError("No feature columns available after excluding ID columns.")

    X = raw_df[feature_cols].copy()
    num_cols = [c for c in feature_cols if pd.api.types.is_numeric_dtype(X[c])]
    cat_cols = [c for c in feature_cols if c not in num_cols]
    for c in cat_cols:
        X[c] = X[c].fillna("missing").astype(str)

    preprocessor = ColumnTransformer(
        transformers=[
            (
                "num",
                Pipeline(steps=[("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]),
                num_cols,
            ),
            (
                "cat",
                Pipeline(
                    steps=[
                        ("imp", SimpleImputer(strategy="constant", fill_value="missing")),
                        ("ohe", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
                    ]
                ),
                cat_cols,
            ),
        ],
        remainder="drop",
    )

    X_transformed = preprocessor.fit_transform(X)
    max_k = min(6, len(X) - 1)
    if n_clusters is not None:
        candidate_ks = [min(n_clusters, max_k)]
    else:
        candidate_ks = list(range(2, max_k + 1)) if max_k >= 2 else [2]

    best_k = candidate_ks[0]
    best_sil = -1.0
    best_km: Optional[KMeans] = None

    for k in candidate_ks:
        km = KMeans(n_clusters=k, n_init=10, random_state=42)
        labels = km.fit_predict(X_transformed)
        if len(set(labels)) > 1 and len(X_transformed) > len(set(labels)):
            sil = float(silhouette_score(X_transformed, labels))
        else:
            sil = 0.0
        if best_km is None or sil > best_sil:
            best_sil = sil
            best_k = k
            best_km = km

    assert best_km is not None
    full_pipe = Pipeline(steps=[("prep", preprocessor), ("km", best_km)])
    labels = best_km.labels_
    total = len(labels)

    profiles: Dict[str, Any] = {}
    for cid in range(best_k):
        mask = labels == cid
        cnt = int(mask.sum())
        sub = X[mask]
        profiles[str(cid)] = {
            "count": cnt,
            "share": round(cnt / total, 6) if total > 0 else 0.0,
            "numeric_means": {
                c: round(float(sub[c].mean()), 4) for c in num_cols if sub[c].notna().any()
            },
        }

    promoted = best_sil > -0.1 and best_k >= 2
    rejection_reason = None if promoted else f"Silhouette score ({best_sil:.4f}) below threshold."

    return ClusteringTrainingOutcome(
        model=full_pipe,
        feature_cols=feature_cols,
        num_cols=num_cols,
        cat_cols=cat_cols,
        n_clusters=best_k,
        metrics={
            "silhouette_score": round(best_sil, 6),
            "inertia": round(float(best_km.inertia_), 6),
            "n_clusters": float(best_k),
        },
        cluster_profiles=profiles,
        promoted=promoted,
        rejection_reason=rejection_reason,
        train_rows=total,
    )
