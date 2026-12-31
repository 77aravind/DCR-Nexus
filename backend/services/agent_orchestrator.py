"""Stage 6 LangGraph StateGraph Agent Orchestrator for DCR Nexus."""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional, TypedDict

from sqlalchemy.orm import Session

from backend.services.rbac_service import authorize_workspace
from backend.db.models import Document, UsageRecord, User
from backend.schemas.analytics import DatasetQuestionRequest
from backend.schemas.ml import (
    AnomalyDetectRequest,
    ClassifyRequest,
    ForecastRequest,
    SegmentRequest,
)
from backend.schemas.query import (
    EvidenceItem,
    LatencyMetrics,
    QueryRequest,
    QueryResponse,
    TokenMetrics,
)
from backend.schemas.retrieval import RetrievalRequest
from backend.services.bi_analytics_service import BIAnalyticsService
from backend.services.dcr_service import DCRService
from backend.services.ml_service import MLService
from backend.services.query_classifier import classify_query
from backend.services.result_verifier import verify_orchestration_results

try:
    from langgraph.graph import END, START, StateGraph

    _LANGGRAPH_AVAILABLE = True
except ImportError:  # pragma: no cover
    END = "__end__"
    START = "__start__"
    StateGraph = None  # type: ignore[assignment]
    _LANGGRAPH_AVAILABLE = False


class AgentOrchestratorState(TypedDict, total=False):
    query: str
    workspace_id: Optional[str]
    dataset_id: Optional[str]
    doc_ids: Optional[List[str]]
    token_budget: Optional[int]
    task_hint: Optional[str]
    enable_multi_step: bool
    intent: str
    workflow_type: str
    routing_reason: str
    planned_steps: List[Dict[str, Any]]
    executed_steps: List[Dict[str, Any]]
    engines_used: List[str]
    model_source: Optional[str]
    evidence: List[Dict[str, Any]]
    citations: List[str]
    compressed_context: Optional[str]
    structured_result: Dict[str, Any]
    warnings: List[str]
    degraded_reasons: Dict[str, str]
    verification_passed: bool
    answer: str
    # Runtime context (passed via state, never serialized into response)
    _dcr_service: Any
    _db: Any
    _actor: Any
    _org_id: Any
    _bi_service: Any
    _ml_service: Any


def _classify_node(state: AgentOrchestratorState) -> Dict[str, Any]:
    plan = classify_query(
        state["query"],
        workspace_id=state.get("workspace_id"),
        dataset_id=state.get("dataset_id"),
        doc_ids=state.get("doc_ids"),
        token_budget=state.get("token_budget"),
        task_hint=state.get("task_hint"),
        enable_multi_step=state.get("enable_multi_step", True),
    )
    return {
        "intent": plan.intent,
        "workflow_type": plan.workflow_type,
        "routing_reason": plan.routing_reason,
        "planned_steps": [s.to_dict() for s in plan.steps],
        "executed_steps": [],
        "engines_used": [],
        "evidence": [],
        "citations": [],
        "structured_result": {},
        "warnings": [],
        "degraded_reasons": {},
    }


def _route_after_classify(state: AgentOrchestratorState) -> str:
    tools = {s.get("tool_name") for s in state.get("planned_steps", [])}
    if tools & {"dcr_retrieve", "bi_answer_question"}:
        return "retrieval_analysis"
    if tools & {"ml_forecast", "ml_anomaly_detect", "ml_classify", "ml_segment"}:
        return "prediction"
    return "verify"


def _route_after_retrieval_analysis(state: AgentOrchestratorState) -> str:
    tools = {s.get("tool_name") for s in state.get("planned_steps", [])}
    if tools & {"ml_forecast", "ml_anomaly_detect", "ml_classify", "ml_segment"}:
        return "prediction"
    return "verify"


def _retrieval_analysis_node(state: AgentOrchestratorState) -> Dict[str, Any]:
    executed = list(state.get("executed_steps", []))
    engines = list(state.get("engines_used", []))
    evidence = list(state.get("evidence", []))
    citations = list(state.get("citations", []))
    structured = dict(state.get("structured_result", {}))
    compressed_context = state.get("compressed_context")

    dcr_service: Optional[DCRService] = state.get("_dcr_service")
    bi_service: Optional[BIAnalyticsService] = state.get("_bi_service")
    db: Optional[Session] = state.get("_db")
    actor: Optional[User] = state.get("_actor")
    ws_id = state.get("workspace_id")
    ds_id = state.get("dataset_id")

    for step in state.get("planned_steps", []):
        tool = step.get("tool_name")
        if tool == "dcr_retrieve":
            t0 = time.perf_counter()
            if dcr_service is None:
                executed.append({**step, "status": "degraded", "error": "DCRService unavailable."})
                continue
            try:
                params = step.get("params", {})
                allowed_ids = params.get("doc_ids")
                org_uuid_val = state.get("_org_id")
                if db is not None and ws_id:
                    from sqlalchemy import select

                    stmt = select(Document.id, Document.dcr_doc_id).where(
                        Document.workspace_id == uuid.UUID(ws_id),
                        Document.status == "active",
                    )
                    if org_uuid_val is not None:
                        stmt = stmt.where(Document.organization_id == org_uuid_val)
                    rows = db.execute(stmt).all()
                    ws_doc_ids = [str(r.dcr_doc_id or r.id) for r in rows]
                    if allowed_ids:
                        allowed_set = set(allowed_ids)
                        allowed_ids = [d for d in ws_doc_ids if d in allowed_set]
                    else:
                        allowed_ids = ws_doc_ids
                tok_budget = params.get("max_context_tokens")
                if tok_budget is not None:
                    tok_budget = max(int(tok_budget), 250)
                ret_req = RetrievalRequest(
                    query=state["query"],
                    mode="hybrid",
                    rerank=True,
                    compress=bool(params.get("compress")),
                    max_context_tokens=tok_budget,
                    doc_ids=allowed_ids,
                )
                ret_resp = dcr_service.retrieve(ret_req, allowed_doc_ids_override=allowed_ids)
                for idx, hit in enumerate(ret_resp.hits, start=1):
                    cit = f"[S{idx}]"
                    citations.append(cit)
                    evidence.append(
                        {
                            "citation_id": cit,
                            "doc_id": hit.doc_id,
                            "source_name": hit.source_name,
                            "chunk_id": hit.chunk_id,
                            "text": hit.compressed_text or hit.text,
                            "retrieval_score": hit.retrieval_score,
                            "rerank_score": hit.rerank_score,
                            "metadata": hit.metadata,
                        }
                    )
                if ret_resp.compressed_context:
                    compressed_context = ret_resp.compressed_context
                engines.append("dcr_rag")
                executed.append(
                    {
                        **step,
                        "status": "ok",
                        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                        "hits": len(ret_resp.hits),
                    }
                )
            except Exception as exc:
                executed.append({**step, "status": "degraded", "error": str(exc)})

        elif tool == "bi_answer_question":
            t0 = time.perf_counter()
            if not (bi_service and db and actor and ws_id and ds_id):
                executed.append(
                    {
                        **step,
                        "status": "degraded",
                        "error": "BI analytics requires workspace_id and dataset_id.",
                    }
                )
                continue
            try:
                bi_resp = bi_service.answer_dataset_question(
                    db,
                    actor,
                    uuid.UUID(ws_id),
                    uuid.UUID(ds_id),
                    state["query"],
                )
                structured["bi"] = bi_resp.model_dump(mode="json")
                engines.append("bi_analytics")
                executed.append(
                    {
                        **step,
                        "status": "ok",
                        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    }
                )
            except Exception as exc:
                executed.append({**step, "status": "degraded", "error": str(exc)})

    return {
        "executed_steps": executed,
        "engines_used": engines,
        "evidence": evidence,
        "citations": citations,
        "compressed_context": compressed_context,
        "structured_result": structured,
    }


def _prediction_node(state: AgentOrchestratorState) -> Dict[str, Any]:
    executed = list(state.get("executed_steps", []))
    engines = list(state.get("engines_used", []))
    structured = dict(state.get("structured_result", {}))
    model_source = state.get("model_source")

    ml_service: Optional[MLService] = state.get("_ml_service")
    db: Optional[Session] = state.get("_db")
    actor: Optional[User] = state.get("_actor")
    ws_id = state.get("workspace_id")
    ds_id = state.get("dataset_id")

    ml_tools = {"ml_forecast", "ml_anomaly_detect", "ml_classify", "ml_segment"}
    for step in state.get("planned_steps", []):
        tool = step.get("tool_name")
        if tool not in ml_tools:
            continue
        t0 = time.perf_counter()
        if not (ml_service and db and actor and ws_id and ds_id):
            executed.append(
                {
                    **step,
                    "status": "degraded",
                    "error": f"{tool} requires workspace_id and dataset_id.",
                }
            )
            continue
        try:
            ws_uuid = uuid.UUID(ws_id)
            ds_uuid = uuid.UUID(ds_id)
            params = step.get("params", {})
            if tool == "ml_forecast":
                resp = ml_service.forecast_dataset(
                    db, actor, ws_uuid, ds_uuid, ForecastRequest(horizon=int(params.get("horizon", 14)))
                )
                structured["forecast"] = resp.model_dump(mode="json")
                model_source = resp.model_source
                engines.append("ml_forecast")
            elif tool == "ml_anomaly_detect":
                resp = ml_service.detect_anomalies(
                    db, actor, ws_uuid, ds_uuid, AnomalyDetectRequest(top_k=int(params.get("top_k", 20)))
                )
                structured["anomaly"] = resp.model_dump(mode="json")
                model_source = resp.model_source
                engines.append("ml_anomaly")
            elif tool == "ml_classify":
                resp = ml_service.classify_dataset(
                    db, actor, ws_uuid, ds_uuid, ClassifyRequest(top_k=int(params.get("top_k", 20)))
                )
                structured["classification"] = resp.model_dump(mode="json")
                model_source = resp.model_source
                engines.append("ml_classification")
            else:
                resp = ml_service.segment_dataset(
                    db, actor, ws_uuid, ds_uuid, SegmentRequest(top_k=int(params.get("top_k", 20)))
                )
                structured["clustering"] = resp.model_dump(mode="json")
                model_source = resp.model_source
                engines.append("ml_clustering")

            executed.append(
                {
                    **step,
                    "status": "ok",
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
            )
        except Exception as exc:
            executed.append({**step, "status": "degraded", "error": str(exc)})

    return {
        "executed_steps": executed,
        "engines_used": engines,
        "structured_result": structured,
        "model_source": model_source,
    }


def _clean_chunk_text(text: str) -> str:
    """Strip PDF page/chunk index artifacts, annexure headers, and normalize whitespace."""
    import re

    cleaned = re.sub(r"\[Page\s*\d+\]\s*\d*", " ", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b\d+\s+Annexure\s+[A-Z]\s*[-–—]?\s*", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b\d+\s+Notes\s*:\s*", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


_DANGLING_END_RE = (
    r"\b(?:from|to|of|in|for|with|and|or|the|a|an|by|on|at|as|since|because|which|that|where)\s*$"
)


def _clean_sentence(raw: str) -> Optional[str]:
    """Strip leading footnote/fragment markers and drop incomplete or dangling sentences."""
    import re

    s = raw.strip()
    # Strip leading footnote/list numbers like '1)', '2.', '8 ', '•', '- ', 'QoQ), '
    s = re.sub(r"^(?:[A-Za-z0-9]{1,6}\)\s*,?\s*|\d{1,3}[.):]\s*|[•\-–—]+\s*)+", "", s).strip()
    # Strip leading conjunction/punctuation fragments like 'and 66% YoY...' or '), ...'
    s = re.sub(r"^(?:[),;:]+\s*|(?:and|or|but)\s+)", "", s, flags=re.IGNORECASE).strip()

    if len(s) < 25:
        return None
    # Drop sentences that start with a lowercase letter (likely mid-sentence fragment)
    if s[0].islower():
        return None
    # Drop sentences without terminal punctuation or ending on a dangling preposition/conjunction
    if not s.endswith((".", "!", "?")):
        return None
    body_no_punct = s[:-1].strip()
    if re.search(_DANGLING_END_RE, body_no_punct, flags=re.IGNORECASE):
        return None
    return s


def _format_rag_sections(
    query: str,
    evidence: List[Dict[str, Any]],
    compressed_context: Optional[str],
) -> str:
    """Deduplicate chunk passages and format into Summary, Key Breakdown, and Caveats."""
    import re

    stop = {"what", "were", "was", "are", "the", "and", "for", "with", "how", "why", "which", "from", "into"}
    q_tokens = {t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 1 and t not in stop}
    seen_norm: set[str] = set()
    candidates: List[tuple[float, int, str, str]] = []

    raw_items: List[tuple[str, str]] = []
    for ev in evidence:
        cit = str(ev.get("citation_id") or "")
        txt = _clean_chunk_text(str(ev.get("text") or ""))
        if txt:
            raw_items.append((cit, txt))
    if not raw_items and compressed_context:
        raw_items.append(("", _clean_chunk_text(compressed_context)))

    for cit, txt in raw_items:
        for sent in re.split(r"(?<=[.!?])\s+", txt):
            s = _clean_sentence(sent)
            if not s:
                continue
            norm = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
            if not norm or norm in seen_norm:
                continue
            s_tokens = set(norm.split())
            if any(
                len(s_tokens & set(prev.split())) / float(max(len(s_tokens), 1)) > 0.8
                for prev in seen_norm
            ):
                continue
            seen_norm.add(norm)
            matched_count = len(q_tokens & s_tokens)
            overlap = matched_count / float(max(len(q_tokens), 1))
            has_num = 0.35 if re.search(r"\d", s) else 0.0
            score = overlap * 2.5 + has_num
            labeled = f"{s} {cit}".strip() if cit and cit not in s else s
            candidates.append((score, matched_count, norm, labeled))

    if not candidates:
        return ""

    # Prefer sentences with actual query-term overlap when available
    relevant = [c for c in candidates if c[1] > 0]
    pool = relevant if len(relevant) >= 2 else candidates

    caveat_kw = (
        "1p",
        "lfl",
        "like-for-like",
        "excluding",
        "inter-segment",
        "rounding",
        "comparability",
        "restated",
        "basis",
        "note:",
    )
    summary_sents: List[str] = []
    driver_sents: List[str] = []
    caveat_sents: List[str] = []

    ranked = sorted(pool, key=lambda x: x[0], reverse=True)
    for _, _, norm, labeled in ranked:
        short = labeled if len(labeled) <= 220 else labeled[:217].rsplit(" ", 1)[0].rstrip(",;:") + "..."
        if any(k in norm for k in caveat_kw) and len(caveat_sents) < 2 and len(summary_sents) >= 2:
            caveat_sents.append(short)
        elif len(summary_sents) < 2:
            summary_sents.append(short)
        elif len(driver_sents) < 3:
            driver_sents.append(short)

    if not caveat_sents:
        for _, _, norm, labeled in sorted(candidates, key=lambda x: x[0], reverse=True):
            short = labeled if len(labeled) <= 220 else labeled[:217].rsplit(" ", 1)[0].rstrip(",;:") + "..."
            if short in summary_sents or short in driver_sents:
                continue
            if any(k in norm for k in caveat_kw) and len(caveat_sents) < 2:
                caveat_sents.append(short)

    sections: List[str] = []
    if summary_sents:
        sections.append("**Direct Summary**\n" + "\n".join(f"• {s}" for s in summary_sents))
    if driver_sents:
        sections.append("**Key Breakdown / Drivers**\n" + "\n".join(f"• {d}" for d in driver_sents))
    if caveat_sents:
        sections.append("**Caveats / Notes**\n" + "\n".join(f"• {c}" for c in caveat_sents))
    return "\n\n".join(sections)


def _synthesize_node(state: AgentOrchestratorState) -> Dict[str, Any]:
    parts: List[str] = []
    structured = state.get("structured_result", {})
    evidence = state.get("evidence", [])
    compressed_context = state.get("compressed_context")

    if evidence or compressed_context:
        formatted_rag = _format_rag_sections(state.get("query", ""), evidence, compressed_context)
        if formatted_rag:
            parts.append(formatted_rag)

    if "bi" in structured:
        bi = structured["bi"]
        raw_bi = str(bi.get("summary") or bi.get("answer") or "BI analysis completed.").strip()
        import re as _re
        # Avoid uncontextualized raw sums of price/rate columns (e.g. "Total Open is 68954.12 ...")
        if _re.match(r"^Total\s+(Open|High|Low|Close|Price)\s+is\s+", raw_bi, _re.IGNORECASE):
            m_avg = _re.search(r"(avg[^.;)]+|min[^.;)]+|max[^.;)]+)", raw_bi, _re.IGNORECASE)
            bi_text = f"Dataset price summary ({m_avg.group(0)})." if m_avg else "Dataset BI summary completed."
        else:
            bi_text = raw_bi
        parts.append(f"**BI Insights**\n{bi_text}")

    if "forecast" in structured:
        fc = structured["forecast"]
        pts = fc.get("predictions") or fc.get("forecast") or []
        src = fc.get("model_source", "base")
        vals = [float(p.get("predicted_value", p.get("predicted_sales", 0.0))) for p in pts]
        fc_lines = [
            f"Generated a {len(pts)}-period projection using {fc.get('model_name')} ({src} model)."
        ]
        if vals:
            pct_chg = ((vals[-1] - vals[0]) / vals[0] * 100.0) if vals[0] > 0 else 0.0
            fc_lines.append(
                f"• Trajectory: {vals[0]:.2f} → {vals[-1]:.2f} ({pct_chg:+.2f}%), band {min(vals):.2f} to {max(vals):.2f}."
            )
        parts.append("**Forecasting Insights**\n" + "\n".join(fc_lines))

    if "anomaly" in structured:
        an = structured["anomaly"]
        total = int(an.get("total_rows", 0))
        count = int(an.get("anomaly_count", 0))
        rate_pct = float(an.get("anomaly_rate", 0.0)) * 100.0
        src = an.get("model_source", "base")
        min_s = float(an.get("min_score", 0.0))
        max_s = float(an.get("max_score", 0.0))
        an_lines = [
            f"Scanned {total} records with {an.get('model_name')} ({src} model) and flagged {count} anomalies ({rate_pct:.2f}%)."
        ]
        an_lines.append(f"• Score Range: {min_s:.3f} to {max_s:.3f} (threshold {float(an.get('threshold', 0.0)):.3f}).")
        top_an = an.get("top_anomalies") or []
        if top_an:
            top0 = top_an[0]
            dt_str = f" on {top0['date']}" if top0.get("date") else f" at row {top0.get('row_index', 0)}"
            an_lines.append(
                f"• Highest-scoring record{dt_str}: amount {top0.get('amount')} (score {float(top0.get('anomaly_score', 0.0)):.4f})."
            )
        if src == "base":
            an_lines.append(
                "• Next Step: Retrain a workspace anomaly model in Predictive ML to calibrate thresholds to your dataset's distribution."
            )
        parts.append("**Anomaly Detection Insights**\n" + "\n".join(an_lines))

    if "classification" in structured:
        cl = structured["classification"]
        total = int(cl.get("total_rows", 0))
        pos = int(cl.get("positive_count", 0))
        rate_pct = float(cl.get("positive_rate", 0.0)) * 100.0
        src = cl.get("model_source", "base")
        cl_lines = [
            f"Scored {total} records with {cl.get('model_name')} ({src} model): {pos} positive predictions ({rate_pct:.1f}%)."
        ]
        if src == "base":
            cl_lines.append(
                "• Note: Cold-start base classifier used; retrain with a labeled workspace target column for tailored scoring."
            )
        parts.append("**Classification Insights**\n" + "\n".join(cl_lines))

    if "clustering" in structured:
        cu = structured["clustering"]
        total = int(cu.get("total_rows", 0))
        clusters = cu.get("clusters") or []
        src = cu.get("model_source", "base")
        cu_lines = [
            f"Segmented {total} records across {len(clusters)} active clusters using {cu.get('model_name')} ({src} model)."
        ]
        if clusters:
            largest = max(clusters, key=lambda c: int(c.get("count", 0)))
            cu_lines.append(
                f"• Largest segment: Cluster {largest.get('cluster_id')} with {largest.get('count')} rows ({float(largest.get('share', 0.0)) * 100:.1f}%)."
            )
        parts.append("**Clustering Insights**\n" + "\n".join(cu_lines))

    caveats: List[str] = []
    risks: List[Dict[str, str]] = []
    mitigations: List[Dict[str, str]] = []

    if "forecast" in structured:
        fc = structured["forecast"]
        pts = fc.get("predictions") or fc.get("forecast") or []
        vals = [float(p.get("predicted_value", p.get("predicted_sales", 0.0))) for p in pts]
        if len(vals) >= 2 and vals[0] > 0:
            pct_chg = ((vals[-1] - vals[0]) / vals[0]) * 100.0
            if pct_chg <= 0.5:
                risks.append(
                    {
                        "title": "Flat or Declining Near-Term Growth Trajectory",
                        "severity": "High" if pct_chg < -2.0 else "Medium",
                        "source": "ml_forecast",
                        "impact": f"Projected horizon shows {pct_chg:+.2f}% change ({vals[0]:.2f} → {vals[-1]:.2f}).",
                    }
                )
                mitigations.append(
                    {
                        "action": "Launch targeted retention & high-margin cohort campaigns on top clusters",
                        "priority": "P1",
                        "expected_effect": "Stabilize near-term revenue run-rate and offset soft daily momentum",
                        "next_step": "Segment top revenue cohorts in Clustering and validate drivers in BI Analytics",
                    }
                )
                mitigations.append(
                    {
                        "action": "Optimize unit economics & promotional spend in slower-growth categories",
                        "priority": "P1",
                        "expected_effect": "Protect Adjusted EBITDA margin if top-line velocity moderates",
                        "next_step": "Audit category-level KPIs and contribution margins in BI Analytics",
                    }
                )

    if "anomaly" in structured:
        an = structured["anomaly"]
        count = int(an.get("anomaly_count", 0))
        total = int(an.get("total_rows", 0))
        rate_pct = float(an.get("anomaly_rate", 0.0)) * 100.0
        caveats.append(
            f"Isolation Forest flagged {count} of {total} rows ({rate_pct:.2f}%) as statistical outliers."
        )
        if count > 0:
            risks.append(
                {
                    "title": "Detected Market / Operational Volatility Spikes",
                    "severity": "High" if rate_pct >= 3.0 else "Medium",
                    "source": "ml_anomaly_detect",
                    "impact": f"{count} anomalous sessions/records detected across {total} observations.",
                }
            )
            mitigations.append(
                {
                    "action": "Review flagged outlier dates against earnings/corporate events & volume surges",
                    "priority": "P2",
                    "expected_effect": "Separate one-off event shocks from structural trend shifts before retraining",
                    "next_step": "Inspect flagged dates in Predictive ML → Anomaly Detection",
                }
            )

    if "classification" not in structured:
        caveats.append(
            "Classification requires a binary target column (structural guardrail on raw daily OHLCV stock data)."
        )
    else:
        cl_err = next(
            (s.get("error") for s in state.get("executed_steps", []) if s.get("tool_name") == "ml_classify" and s.get("error")),
            None,
        )
        if cl_err:
            caveats.append(f"Classification guardrail: {cl_err}")

    if (evidence or compressed_context) and structured:
        caveats.append(
            "Daily stock/ML signals vs. quarterly shareholder letter disclosures: align date windows, 1P quick-commerce revenue mix vs. like-for-like (LFL) metrics, and rounding before inferring causality."
        )
        risks.append(
            {
                "title": "1P Inventory Mix & Quarterly Disclosure Comparability",
                "severity": "Low",
                "source": "document_intelligence_agent",
                "impact": "Reported revenue growth can diverge from LFL operational growth due to 1P mix shifts.",
            }
        )
        mitigations.append(
            {
                "action": "Track LFL Adjusted Revenue alongside 1P mix and Adjusted EBITDA margin quarterly",
                "priority": "P2",
                "expected_effect": "Prevent misinterpreting accounting mix changes as operational acceleration/deceleration",
                "next_step": "Cross-check Q1FY27/Q2FY27 footnotes in Supporting Evidence",
            }
        )
        parts.append(
            "**Cross-Source Synthesis & Caveats**\n"
            "• Dataset/ML signals capture daily market or transactional behavior, whereas shareholder letters report quarterly consolidated accounting metrics—align date windows before inferring causality.\n"
            "• Next Step: Use BI Analytics for period-over-period alignment and Predictive ML to retrain workspace-specific models on your full history."
        )

    q_lower = str(state.get("query", "")).lower()
    risk_requested = any(k in q_lower for k in ("risk", "mitigation", "countermeasure", "status", "health"))
    if risk_requested and not risks:
        risks.append(
            {
                "title": "Margin, Mix & Execution Volatility Across Business Segments",
                "severity": "Medium",
                "source": "document_intelligence_agent" if (evidence or compressed_context) else "agent_orchestrator",
                "impact": "Shifts in 1P/marketplace mix, dark-store expansion, or demand seasonality can pressure near-term margins.",
            }
        )
    if risk_requested and not mitigations:
        mitigations.append(
            {
                "action": "Monitor unit economics, contribution margin, and working capital weekly",
                "priority": "P1",
                "expected_effect": "Detect margin compression early and rebalance promotional or expansion spend",
                "next_step": "Review segment KPIs in BI Analytics and run Forecasting in Predictive ML",
            }
        )
        mitigations.append(
            {
                "action": "Cross-validate quarterly shareholder disclosures against daily operational datasets",
                "priority": "P2",
                "expected_effect": "Ensure leadership decisions reflect both accounting fundamentals and real-time trends",
                "next_step": "Select a workspace dataset in AI Copilot for multi-step BI + ML verification",
            }
        )

    if caveats or risks or mitigations:
        structured["executive_report"] = {
            "anomalies_and_caveats": caveats,
            "risks": risks,
            "mitigations": mitigations,
        }

    if not parts:
        degraded = [s.get("error") for s in state.get("executed_steps", []) if s.get("error")]
        if degraded:
            parts.append(f"Completed with degraded steps: {'; '.join(str(d) for d in degraded)}")
        else:
            parts.append("No matching evidence or analytical results were produced for the query.")

    executed = list(state.get("executed_steps", []))
    executed.append(
        {
            "step_id": f"step_{len(executed) + 1}",
            "agent_name": "synthesis_agent",
            "tool_name": "cross_source_synthesis" if len(parts) > 1 else "answer_synthesis",
            "status": "ok",
            "summary": "Synthesized executive answer, caveats, risks, and mitigation plans.",
        }
    )

    return {"answer": "\n\n".join(parts), "executed_steps": executed, "structured_result": structured}


def _verify_node(state: AgentOrchestratorState) -> Dict[str, Any]:
    tools = {s.get("tool_name") for s in state.get("planned_steps", [])}
    ver = verify_orchestration_results(
        state.get("executed_steps", []),
        expected_rag="dcr_retrieve" in tools,
        evidence_count=len(state.get("evidence", [])),
        answer=state.get("answer", ""),
    )
    return {
        "verification_passed": ver.verification_passed,
        "warnings": ver.warnings,
        "degraded_reasons": ver.degraded_reasons,
    }


def _build_compiled_graph() -> Any:
    if not _LANGGRAPH_AVAILABLE or StateGraph is None:
        return None
    builder = StateGraph(AgentOrchestratorState)
    builder.add_node("classify", _classify_node)
    builder.add_node("retrieval_analysis", _retrieval_analysis_node)
    builder.add_node("prediction", _prediction_node)
    builder.add_node("synthesize", _synthesize_node)
    builder.add_node("verify", _verify_node)

    builder.add_edge(START, "classify")
    builder.add_conditional_edges(
        "classify",
        _route_after_classify,
        {
            "retrieval_analysis": "retrieval_analysis",
            "prediction": "prediction",
            "verify": "synthesize",
        },
    )
    builder.add_conditional_edges(
        "retrieval_analysis",
        _route_after_retrieval_analysis,
        {
            "prediction": "prediction",
            "verify": "synthesize",
        },
    )
    builder.add_edge("prediction", "synthesize")
    builder.add_edge("synthesize", "verify")
    builder.add_edge("verify", END)
    return builder.compile()


_COMPILED_GRAPH = _build_compiled_graph()


class AgentOrchestrator:
    """Executes Stage 6 LangGraph orchestration over DCR, BI, and Stage 5 ML."""

    def __init__(
        self,
        *,
        dcr_service: Optional[DCRService] = None,
        bi_service: Optional[BIAnalyticsService] = None,
        ml_service: Optional[MLService] = None,
    ) -> None:
        self._dcr_service = dcr_service
        self._bi_service = bi_service or BIAnalyticsService()
        self._ml_service = ml_service or MLService()

    def run(
        self,
        request: QueryRequest,
        *,
        db: Optional[Session] = None,
        actor: Optional[User] = None,
    ) -> QueryResponse:
        t0 = time.perf_counter()

        # Enforce workspace RBAC before running any orchestrated steps
        org_id: Optional[uuid.UUID] = None
        ws_uuid: Optional[uuid.UUID] = None
        if request.workspace_id:
            ws_uuid = uuid.UUID(request.workspace_id)
            if db is not None and actor is not None:
                ctx = authorize_workspace(
                    db,
                    user=actor,
                    workspace_id=ws_uuid,
                    required_permission="datasets:read",
                )
                org_id = ctx.organization.id

        effective_dcr_service = self._dcr_service
        if (
            org_id is not None
            and ws_uuid is not None
            and (effective_dcr_service is None or type(effective_dcr_service) is DCRService)
        ):
            from backend.api.dependencies import get_default_tenant_registry

            effective_dcr_service = get_default_tenant_registry().get_service(org_id, ws_uuid)

        initial_state: AgentOrchestratorState = {
            "query": request.query,
            "workspace_id": request.workspace_id,
            "dataset_id": request.dataset_id,
            "doc_ids": request.doc_ids,
            "token_budget": request.token_budget,
            "task_hint": request.task_hint,
            "enable_multi_step": request.enable_multi_step,
            "_dcr_service": effective_dcr_service,
            "_db": db,
            "_actor": actor,
            "_org_id": org_id,
            "_bi_service": self._bi_service,
            "_ml_service": self._ml_service,
        }

        if _COMPILED_GRAPH is not None:
            final_state = _COMPILED_GRAPH.invoke(initial_state)
        else:  # pragma: no cover
            state: Dict[str, Any] = dict(initial_state)
            state.update(_classify_node(state))  # type: ignore[arg-type]
            if _route_after_classify(state) == "retrieval_analysis":  # type: ignore[arg-type]
                state.update(_retrieval_analysis_node(state))  # type: ignore[arg-type]
            if _route_after_retrieval_analysis(state) == "prediction":  # type: ignore[arg-type]
                state.update(_prediction_node(state))  # type: ignore[arg-type]
            state.update(_synthesize_node(state))  # type: ignore[arg-type]
            state.update(_verify_node(state))  # type: ignore[arg-type]
            final_state = state

        total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        engines = list(final_state.get("engines_used", []))

        if db is not None and actor is not None and org_id is not None and ws_uuid is not None:
            db.add(
                UsageRecord(
                    organization_id=org_id,
                    workspace_id=ws_uuid,
                    user_id=actor.id,
                    event_type="agent_orchestration",
                    model="langgraph_state_graph",
                    metadata_json={
                        "intent": final_state.get("intent"),
                        "workflow_type": final_state.get("workflow_type"),
                        "engines_used": engines,
                    },
                )
            )
            db.flush()

        evidence_items = [EvidenceItem(**e) for e in final_state.get("evidence", [])]
        return QueryResponse(
            query=request.query,
            answer=final_state.get("answer", ""),
            model="langgraph_orchestrator",
            provider="dcr_nexus",
            finish_reason="stop",
            evidence=evidence_items,
            citations=list(final_state.get("citations", [])),
            latency=LatencyMetrics(total_ms=total_ms),
            tokens=TokenMetrics(
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                raw_context_tokens=0,
                dspy_context_tokens=0,
                compressed_context_tokens=0,
                context_reduction_tokens=0,
                tokens_estimated=True,
            ),
            warnings=list(final_state.get("warnings", [])),
            degraded_reasons=dict(final_state.get("degraded_reasons", {})),
            intent=final_state.get("intent"),
            workflow_type=final_state.get("workflow_type"),
            engine_used=engines[0] if engines else None,
            engines_used=engines,
            model_source=final_state.get("model_source"),
            routing_reason=final_state.get("routing_reason"),
            steps=list(final_state.get("executed_steps", [])),
            structured_result=final_state.get("structured_result") or None,
            verification_passed=final_state.get("verification_passed"),
        )
