"""Result verification for Stage 6 Agent Orchestration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class VerificationResult:
    verification_passed: bool
    warnings: List[str] = field(default_factory=list)
    degraded_reasons: Dict[str, str] = field(default_factory=dict)
    step_statuses: Dict[str, str] = field(default_factory=dict)


def verify_orchestration_results(
    steps: List[Dict[str, Any]],
    *,
    expected_rag: bool = False,
    evidence_count: int = 0,
    answer: str = "",
) -> VerificationResult:
    """Validate executed step outcomes, evidence presence, and answer completeness."""
    warnings: List[str] = []
    degraded_reasons: Dict[str, str] = {}
    step_statuses: Dict[str, str] = {}
    any_failed = False

    for step in steps:
        sid = str(step.get("step_id", "unknown"))
        status = str(step.get("status", "ok"))
        step_statuses[sid] = status
        if status == "failed":
            any_failed = True
            err = str(step.get("error") or "Step execution failed.")
            degraded_reasons[sid] = err
            warnings.append(f"{sid} ({step.get('tool_name', 'tool')}): {err}")
        elif status == "degraded":
            reason = str(step.get("error") or "Step returned degraded output.")
            degraded_reasons[sid] = reason
            warnings.append(f"{sid} ({step.get('tool_name', 'tool')}): {reason}")

    if expected_rag and evidence_count == 0:
        warnings.append("No supporting document evidence was retrieved for RAG step.")

    if not answer.strip():
        warnings.append("Synthesized answer is empty.")
        any_failed = True

    return VerificationResult(
        verification_passed=not any_failed,
        warnings=warnings,
        degraded_reasons=degraded_reasons,
        step_statuses=step_statuses,
    )
