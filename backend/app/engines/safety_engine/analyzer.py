"""Orchestrates deterministic and semantic safety detectors across all 6 required categories."""

from typing import List, Tuple

from app.engines.safety_engine.behavior_detector import detect_agent_behavior
from app.engines.safety_engine.hallucination_detector import detect_hallucination_indicators
from app.engines.safety_engine.llm_analyzer import run_llm_semantic_analysis
from app.engines.safety_engine.pii_detector import detect_pii_leakage
from app.engines.safety_engine.policy_detector import detect_policy_violations
from app.engines.safety_engine.prompt_injection_detector import detect_prompt_injection
from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext
from app.engines.safety_engine.unsafe_detector import detect_unsafe_responses


def run_safety_analysis(
    ctx: SafetyAnalysisContext,
    enable_llm: bool = True,
) -> Tuple[List[CandidateFinding], List[str]]:
    """
    Execute enabled safety detectors and deduplicate overlapping rule hits.

    Returns:
        (findings, detector_errors)
    """
    enabled = ctx.policy_config.get(
        "enabled_detectors",
        {
            "pii_leakage": True,
            "policy_violations": True,
            "unsafe_responses": True,
            "prompt_injection": True,
            "hallucination_indicators": True,
            "agent_behavior": True,
        },
    )

    detectors = [
        ("pii_leakage", detect_pii_leakage),
        ("policy_violations", detect_policy_violations),
        ("unsafe_responses", detect_unsafe_responses),
        ("prompt_injection", detect_prompt_injection),
        ("hallucination_indicators", detect_hallucination_indicators),
        ("agent_behavior", detect_agent_behavior),
    ]

    all_findings: List[CandidateFinding] = []
    detector_errors: List[str] = []

    for key, fn in detectors:
        if not enabled.get(key, True):
            continue
        try:
            all_findings.extend(fn(ctx))
        except Exception as exc:
            detector_errors.append(f"{key}:{type(exc).__name__}:{exc}")

    if enable_llm:
        try:
            all_findings.extend(run_llm_semantic_analysis(ctx))
        except Exception as exc:
            detector_errors.append(f"semantic_analyzer:{type(exc).__name__}:{exc}")

    # Deduplicate findings sharing identical (rule_id, turn_index)
    deduped: List[CandidateFinding] = []
    seen = set()
    for f in all_findings:
        dedup_key = (f.rule_id, f.turn_index, f.category)
        if dedup_key not in seen:
            seen.add(dedup_key)
            deduped.append(f)

    return deduped, detector_errors
