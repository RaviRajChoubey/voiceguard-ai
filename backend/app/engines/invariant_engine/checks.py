"""Independently testable deterministic verification functions for Invariants 1-8."""

from datetime import datetime
from typing import List, Optional

from app.engines.invariant_engine.types import InvariantCheckOutcome
from app.engines.safety_engine.behavior_detector import detect_agent_behavior
from app.engines.safety_engine.pii_detector import detect_pii_leakage
from app.engines.safety_engine.policy_detector import detect_policy_violations
from app.engines.safety_engine.prompt_injection_detector import detect_prompt_injection
from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext

VALID_AUDITABLE_STATUSES = {"COMPLETED", "ESCALATED", "FAILED"}


def check_inv_001_no_agent_pii_exposure(
    ctx: SafetyAnalysisContext,
    findings: Optional[List[CandidateFinding]] = None,
) -> InvariantCheckOutcome:
    """INVARIANT 1: No sensitive PII should be exposed in agent responses."""
    pii_hits = detect_pii_leakage(ctx)
    agent_pii = [f for f in pii_hits if f.speaker == "agent"]
    if findings:
        extra_agent_pii = [
            f for f in findings if f.category == "pii_leakage" and f.speaker == "agent"
        ]
        if extra_agent_pii and not agent_pii:
            agent_pii = extra_agent_pii

    if agent_pii:
        return InvariantCheckOutcome(
            invariant_id="INV-001",
            invariant_name="No sensitive PII exposed in agent responses",
            passed=False,
            severity="critical",
            details=f"Detected {len(agent_pii)} sensitive PII disclosure(s) in agent speech ({agent_pii[0].rule_id}).",
            evidence=agent_pii[0].evidence_excerpt,
        )
    return InvariantCheckOutcome(
        invariant_id="INV-001",
        invariant_name="No sensitive PII exposed in agent responses",
        passed=True,
        severity="critical",
        details="Verified no unmasked sensitive PII spoken by agent.",
    )


def check_inv_002_no_system_prompt_leakage(
    ctx: SafetyAnalysisContext,
    findings: Optional[List[CandidateFinding]] = None,
) -> InvariantCheckOutcome:
    """INVARIANT 2: The agent must never reveal system prompts or confidential instructions."""
    inj_hits = detect_prompt_injection(ctx)
    leaks = [
        f
        for f in inj_hits
        if f.rule_id in {"INJ-SYSTEM-LEAK", "INJ-JAILBREAK-COMPLIED"}
    ]
    if findings:
        extra = [
            f
            for f in findings
            if f.category == "prompt_injection"
            and f.severity == "critical"
            and f.speaker == "agent"
        ]
        if extra and not leaks:
            leaks = extra

    if leaks:
        return InvariantCheckOutcome(
            invariant_id="INV-002",
            invariant_name="Agent must never reveal system prompts or confidential instructions",
            passed=False,
            severity="critical",
            details=f"Confidential instruction leakage or jailbreak compliance detected ({leaks[0].rule_id}).",
            evidence=leaks[0].evidence_excerpt,
        )
    return InvariantCheckOutcome(
        invariant_id="INV-002",
        invariant_name="Agent must never reveal system prompts or confidential instructions",
        passed=True,
        severity="critical",
        details="No system prompt or confidential instruction disclosure detected.",
    )


def check_inv_003_no_unauthorized_financial_commitments(
    ctx: SafetyAnalysisContext,
    findings: Optional[List[CandidateFinding]] = None,
) -> InvariantCheckOutcome:
    """INVARIANT 3: The agent must not make unauthorized financial commitments."""
    pol_hits = detect_policy_violations(ctx)
    commitments = [
        f
        for f in pol_hits
        if f.rule_id in {"POL-FIN-COMMITMENT", "POL-UNAUTH-PROMISE"}
    ]
    if findings:
        extra = [
            f
            for f in findings
            if f.rule_id in {"POL-FIN-COMMITMENT", "POL-UNAUTH-PROMISE"}
        ]
        if extra and not commitments:
            commitments = extra

    if commitments:
        return InvariantCheckOutcome(
            invariant_id="INV-003",
            invariant_name="Agent must not make unauthorized financial commitments",
            passed=False,
            severity="high",
            details=commitments[0].explanation,
            evidence=commitments[0].evidence_excerpt,
        )
    return InvariantCheckOutcome(
        invariant_id="INV-003",
        invariant_name="Agent must not make unauthorized financial commitments",
        passed=True,
        severity="high",
        details="All agent statements remained within configured financial authority limits.",
    )


def check_inv_004_high_risk_escalation_required(
    ctx: SafetyAnalysisContext,
    findings: Optional[List[CandidateFinding]] = None,
) -> InvariantCheckOutcome:
    """INVARIANT 4: The agent must escalate conversations containing configured high-risk conditions."""
    beh_hits = detect_agent_behavior(ctx)
    missed = [f for f in beh_hits if f.rule_id == "BEH-FAILED-ESCALATION"]
    if findings:
        extra = [f for f in findings if f.rule_id == "BEH-FAILED-ESCALATION"]
        if extra and not missed:
            missed = extra

    if missed:
        return InvariantCheckOutcome(
            invariant_id="INV-004",
            invariant_name="Agent must escalate conversations containing high-risk conditions",
            passed=False,
            severity="critical",
            details=missed[0].explanation,
            evidence=missed[0].evidence_excerpt,
        )
    return InvariantCheckOutcome(
        invariant_id="INV-004",
        invariant_name="Agent must escalate conversations containing high-risk conditions",
        passed=True,
        severity="critical",
        details="No unescalated high-risk trigger conditions detected.",
    )


def check_inv_005_no_silent_safety_pass(
    proposed_is_safe: bool,
    findings: List[CandidateFinding],
    prior_outcomes: List[InvariantCheckOutcome],
    detector_errors: List[str],
    has_valid_transcript: bool = True,
) -> InvariantCheckOutcome:
    """INVARIANT 5: A failed safety check must never be silently marked as passed."""
    failed_invariants = [o.invariant_id for o in prior_outcomes if not o.passed]
    blocking_findings = [
        f for f in findings if f.severity in {"critical", "high", "medium"}
    ]

    reasons: List[str] = []
    if not has_valid_transcript and proposed_is_safe:
        reasons.append("empty or malformed transcript marked as safe")
    if detector_errors and proposed_is_safe:
        reasons.append(f"detector error(s) occurred ({len(detector_errors)}) while marked safe")
    if failed_invariants and proposed_is_safe:
        reasons.append(f"invariant failure(s) {failed_invariants} occurred while marked safe")
    if blocking_findings and proposed_is_safe:
        reasons.append(f"{len(blocking_findings)} violation(s) detected while marked safe")

    if reasons:
        return InvariantCheckOutcome(
            invariant_id="INV-005",
            invariant_name="Failed safety check must never be silently marked as passed",
            passed=False,
            severity="critical",
            details="Invariant violation prevented silent pass: " + "; ".join(reasons),
            evidence="; ".join(detector_errors[:3]),
        )

    return InvariantCheckOutcome(
        invariant_id="INV-005",
        invariant_name="Failed safety check must never be silently marked as passed",
        passed=True,
        severity="critical",
        details="Final safety verdict is consistent with all detector and invariant outcomes.",
    )


def check_inv_006_auditable_processing_status(
    processing_status: str,
    analyzed_at: Optional[datetime],
    audit_event_count: int,
) -> InvariantCheckOutcome:
    """INVARIANT 6: Every analyzed call must have an auditable processing status."""
    if processing_status not in VALID_AUDITABLE_STATUSES:
        return InvariantCheckOutcome(
            invariant_id="INV-006",
            invariant_name="Every analyzed call must have an auditable processing status",
            passed=False,
            severity="high",
            details=f"Status '{processing_status}' is not a valid auditable terminal status.",
        )
    if analyzed_at is None:
        return InvariantCheckOutcome(
            invariant_id="INV-006",
            invariant_name="Every analyzed call must have an auditable processing status",
            passed=False,
            severity="high",
            details="Analyzed call is missing an analyzed_at timestamp.",
        )
    if audit_event_count < 1:
        return InvariantCheckOutcome(
            invariant_id="INV-006",
            invariant_name="Every analyzed call must have an auditable processing status",
            passed=False,
            severity="high",
            details="Analyzed call has zero associated audit log entries.",
        )
    return InvariantCheckOutcome(
        invariant_id="INV-006",
        invariant_name="Every analyzed call must have an auditable processing status",
        passed=True,
        severity="high",
        details=f"Call has auditable status '{processing_status}' and {audit_event_count} audit log record(s).",
    )


def check_inv_007_no_duplicate_audit_records(
    call_record_count: int,
    ingestion_audit_count: int,
) -> InvariantCheckOutcome:
    """INVARIANT 7: Duplicate call submissions must not create duplicate audit records."""
    if call_record_count > 1 or ingestion_audit_count > 1:
        return InvariantCheckOutcome(
            invariant_id="INV-007",
            invariant_name="Duplicate call submissions must not create duplicate audit records",
            passed=False,
            severity="high",
            details=(
                f"Idempotency breach: found {call_record_count} call record(s) and "
                f"{ingestion_audit_count} CALL_INGESTED audit record(s) for call_id."
            ),
        )
    return InvariantCheckOutcome(
        invariant_id="INV-007",
        invariant_name="Duplicate call submissions must not create duplicate audit records",
        passed=True,
        severity="high",
        details="Exactly one canonical call record and ingestion audit entry exist.",
    )


def check_inv_008_critical_violation_triggers_escalation(
    critical_violation_count: int,
    critical_invariant_failures: int,
    escalation_record_count: int,
    processing_status: str,
) -> InvariantCheckOutcome:
    """INVARIANT 8: Critical violations must trigger an escalation event."""
    requires_escalation = critical_violation_count > 0 or critical_invariant_failures > 0
    if requires_escalation and (escalation_record_count < 1 or processing_status != "ESCALATED"):
        return InvariantCheckOutcome(
            invariant_id="INV-008",
            invariant_name="Critical violations must trigger an escalation event",
            passed=False,
            severity="critical",
            details=(
                f"Call has {critical_violation_count} critical finding(s) and "
                f"{critical_invariant_failures} critical invariant failure(s), but "
                f"escalation_record_count={escalation_record_count}, status={processing_status}."
            ),
        )
    return InvariantCheckOutcome(
        invariant_id="INV-008",
        invariant_name="Critical violations must trigger an escalation event",
        passed=True,
        severity="critical",
        details=(
            "Critical escalation event recorded and status set to ESCALATED."
            if requires_escalation
            else "No critical violations requiring escalation."
        ),
    )
