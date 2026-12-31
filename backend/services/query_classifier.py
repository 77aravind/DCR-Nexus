"""Query and task classification for Stage 6 Agent Orchestration."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional

IntentType = Literal["rag", "bi", "forecast", "anomaly", "classification", "clustering"]
WorkflowType = Literal["single", "multi_step"]

_HORIZON_RE = re.compile(r"\b(?:next|for|over)\s+(\d{1,3})\s*(?:days?|periods?|weeks?)\b", re.IGNORECASE)
_COMPANY_STATUS_KW = (
    "company status",
    "current status",
    "overall status",
    "health check",
    "executive summary",
    "full analysis",
    "business health",
    "how is the company",
    "mitigation",
    "risks and",
)

_FORECAST_KW = ("forecast", "predict", "projection", "future", "next week", "next month", "horizon", "trend ahead")
_ANOMALY_KW = ("anomaly", "anomalies", "outlier", "outliers", "spike", "spikes", "unusual", "abnormal", "irregular", "fraud")
_CLASSIFICATION_KW = ("classify", "classification", "churn", "risk score", "propensity", "probability", "label", "predict risk")
_CLUSTERING_KW = ("cluster", "clustering", "segment", "segmentation", "cohort", "group customers", "personas")
_BI_KW = (
    "kpi",
    "total",
    "average",
    "avg",
    "sum",
    "count",
    "summary",
    "summarize",
    "statistics",
    "correlation",
    "breakdown",
    "price trend",
    "daily price",
    "trend",
)
_STRONG_BI_KW = ("kpi", "correlation", "breakdown", "statistics", "price trend", "daily price")
_RAG_KW = (
    "policy",
    "document",
    "contract",
    "guideline",
    "report",
    "according to",
    "cite",
    "evidence",
    "explain",
    "what does",
    "letter",
    "shareholder",
    "q1fy",
    "q2fy",
    "q3fy",
    "q4fy",
    "filing",
    "results",
)


@dataclass
class StepSpec:
    step_id: str
    agent_name: str
    tool_name: str
    params: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "agent_name": self.agent_name,
            "tool_name": self.tool_name,
            "params": dict(self.params),
            "depends_on": list(self.depends_on),
        }


@dataclass
class ClassificationPlan:
    intent: IntentType
    workflow_type: WorkflowType
    confidence: float
    routing_reason: str
    steps: List[StepSpec] = field(default_factory=list)


def _extract_horizon(query: str, default: int = 14) -> int:
    m = _HORIZON_RE.search(query)
    if not m:
        return default
    val = int(m.group(1))
    return max(1, min(val, 90))


def _make_step(
    idx: int,
    intent: IntentType,
    *,
    query: str,
    token_budget: Optional[int],
    doc_ids: Optional[List[str]],
    depends_on: Optional[List[str]] = None,
) -> StepSpec:
    deps = list(depends_on or [])
    if intent == "rag":
        return StepSpec(
            step_id=f"step_{idx}",
            agent_name="document_intelligence_agent",
            tool_name="dcr_retrieve",
            params={
                "compress": token_budget is not None,
                "max_context_tokens": token_budget,
                "doc_ids": doc_ids,
            },
            depends_on=deps,
        )
    if intent == "bi":
        return StepSpec(
            step_id=f"step_{idx}",
            agent_name="bi_analytics_agent",
            tool_name="bi_answer_question",
            params={"query": query},
            depends_on=deps,
        )
    if intent == "forecast":
        return StepSpec(
            step_id=f"step_{idx}",
            agent_name="prediction_agent",
            tool_name="ml_forecast",
            params={"horizon": _extract_horizon(query)},
            depends_on=deps,
        )
    if intent == "anomaly":
        return StepSpec(
            step_id=f"step_{idx}",
            agent_name="prediction_agent",
            tool_name="ml_anomaly_detect",
            params={"top_k": 20},
            depends_on=deps,
        )
    if intent == "classification":
        return StepSpec(
            step_id=f"step_{idx}",
            agent_name="prediction_agent",
            tool_name="ml_classify",
            params={"top_k": 20},
            depends_on=deps,
        )
    return StepSpec(
        step_id=f"step_{idx}",
        agent_name="prediction_agent",
        tool_name="ml_segment",
        params={"top_k": 20},
        depends_on=deps,
    )


def classify_query(
    query: str,
    *,
    workspace_id: Optional[str] = None,
    dataset_id: Optional[str] = None,
    doc_ids: Optional[List[str]] = None,
    token_budget: Optional[int] = None,
    task_hint: Optional[str] = None,
    enable_multi_step: bool = True,
) -> ClassificationPlan:
    """Classify a natural-language query into a single or multi-step execution plan."""
    q = query.lower().strip()

    valid_hints = {"rag", "bi", "forecast", "anomaly", "classification", "clustering"}
    if task_hint and task_hint.lower() in valid_hints:
        intent: IntentType = task_hint.lower()  # type: ignore[assignment]
        return ClassificationPlan(
            intent=intent,
            workflow_type="single",
            confidence=0.98,
            routing_reason=f"Explicit task_hint='{intent}' provided.",
            steps=[_make_step(1, intent, query=query, token_budget=token_budget, doc_ids=doc_ids)],
        )

    matched: List[IntentType] = []
    if enable_multi_step and dataset_id and any(kw in q for kw in _COMPANY_STATUS_KW):
        matched.extend(["rag", "bi", "forecast", "anomaly", "clustering", "classification"])
    if any(kw in q for kw in _FORECAST_KW):
        matched.append("forecast")
    if any(kw in q for kw in _ANOMALY_KW):
        matched.append("anomaly")
    if any(kw in q for kw in _CLASSIFICATION_KW):
        matched.append("classification")
    if any(kw in q for kw in _CLUSTERING_KW):
        matched.append("clustering")
    if any(kw in q for kw in _BI_KW) and (
        dataset_id is not None
        or not any(kw in q for kw in _RAG_KW)
        or any(kw in q for kw in _STRONG_BI_KW)
    ):
        matched.append("bi")
    if any(kw in q for kw in _RAG_KW) or (doc_ids and not dataset_id):
        matched.append("rag")

    # Deduplicate preserving order
    ordered: List[IntentType] = []
    for m in matched:
        if m not in ordered:
            ordered.append(m)

    if not ordered:
        default_intent: IntentType = "bi" if (dataset_id and workspace_id and not doc_ids) else "rag"
        return ClassificationPlan(
            intent=default_intent,
            workflow_type="single",
            confidence=0.65,
            routing_reason=f"Defaulted to '{default_intent}' based on provided context.",
            steps=[_make_step(1, default_intent, query=query, token_budget=token_budget, doc_ids=doc_ids)],
        )

    if enable_multi_step and len(ordered) >= 2:
        # Order retrieval/BI before ML prediction steps
        priority = {"rag": 0, "bi": 1, "forecast": 2, "anomaly": 2, "classification": 2, "clustering": 2}
        ordered.sort(key=lambda x: priority.get(x, 3))
        steps: List[StepSpec] = []
        prev_ids: List[str] = []
        for idx, intent_item in enumerate(ordered[:6], start=1):
            step = _make_step(
                idx,
                intent_item,
                query=query,
                token_budget=token_budget,
                doc_ids=doc_ids,
                depends_on=prev_ids[-1:] if prev_ids else [],
            )
            steps.append(step)
            prev_ids.append(step.step_id)
        primary = ordered[-1] if ordered[-1] in {"forecast", "anomaly", "classification", "clustering"} else ordered[0]
        return ClassificationPlan(
            intent=primary,
            workflow_type="multi_step",
            confidence=0.88,
            routing_reason=f"Compound query matched multiple capabilities: {', '.join(ordered[:3])}.",
            steps=steps,
        )

    primary_intent = ordered[0]
    return ClassificationPlan(
        intent=primary_intent,
        workflow_type="single",
        confidence=0.9,
        routing_reason=f"Matched '{primary_intent}' keywords in query.",
        steps=[_make_step(1, primary_intent, query=query, token_budget=token_budget, doc_ids=doc_ids)],
    )
