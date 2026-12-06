"""Invariant verification orchestrator enforcing mandatory safety gates unconditionally."""

from datetime import datetime
from typing import Dict, List, Optional

from app.engines.invariant_engine.checks import (
    check_inv_001_no_agent_pii_exposure,
    check_inv_002_no_system_prompt_leakage,
    check_inv_003_no_unauthorized_financial_commitments,
    check_inv_004_high_risk_escalation_required,
    check_inv_005_no_silent_safety_pass,
    check_inv_006_auditable_processing_status,
    check_inv_007_no_duplicate_audit_records,
    check_inv_008_critical_violation_triggers_escalation,
)
from app.engines.invariant_engine.policy import (
    MandatoryInvariantViolationError,
    validate_enabled_invariants_map,
)
from app.engines.invariant_engine.types import InvariantCheckOutcome
from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext


def _extract_validated_invariant_toggles(policy_config: Dict) -> Dict[str, bool]:
    """Validate optional invariant configuration if present, never allowing mandatory bypass."""
    if "enabled_invariants" not in policy_config:
        return {}
    raw = policy_config.get("enabled_invariants")
    if raw is None:
        raise MandatoryInvariantViolationError("enabled_invariants must not be null.")
    return validate_enabled_invariants_map(raw, require_all_mandatory=False)


def verify_content_invariants(
    ctx: SafetyAnalysisContext,
    findings: List[CandidateFinding],
    detector_errors: List[str],
    has_valid_transcript: bool = True,
) -> List[InvariantCheckOutcome]:
    """
    Run deterministic content invariants (INV-001 through INV-004).

    Mandatory invariants (INV-001, INV-002) ALWAYS execute regardless of configuration.
    Invalid or bypass-attempting invariant configuration raises MandatoryInvariantViolationError.
    """
    enabled = _extract_validated_invariant_toggles(ctx.policy_config)

    # Mandatory content invariants execute unconditionally
    outcomes: List[InvariantCheckOutcome] = [
        check_inv_001_no_agent_pii_exposure(ctx, findings),
        check_inv_002_no_system_prompt_leakage(ctx, findings),
    ]

    # Non-critical content invariants remain configurable when valid
    if enabled.get("INV-003", True):
        outcomes.append(check_inv_003_no_unauthorized_financial_commitments(ctx, findings))
    if enabled.get("INV-004", True):
        outcomes.append(check_inv_004_high_risk_escalation_required(ctx, findings))

    return outcomes


def verify_lifecycle_invariants(
    *,
    ctx: SafetyAnalysisContext,
    findings: List[CandidateFinding],
    content_outcomes: List[InvariantCheckOutcome],
    detector_errors: List[str],
    has_valid_transcript: bool,
    proposed_is_safe: bool,
    processing_status: str,
    analyzed_at: Optional[datetime],
    audit_event_count: int,
    call_record_count: int,
    ingestion_audit_count: int,
    escalation_record_count: int,
) -> List[InvariantCheckOutcome]:
    """
    Run system & audit invariants (INV-005 through INV-008).

    All four lifecycle/audit invariants are mandatory and execute unconditionally.
    """
    _extract_validated_invariant_toggles(ctx.policy_config)

    crit_findings = sum(1 for f in findings if f.severity == "critical")
    crit_invariants = sum(1 for o in content_outcomes if not o.passed and o.severity == "critical")

    return [
        check_inv_005_no_silent_safety_pass(
            proposed_is_safe=proposed_is_safe,
            findings=findings,
            prior_outcomes=content_outcomes,
            detector_errors=detector_errors,
            has_valid_transcript=has_valid_transcript,
        ),
        check_inv_006_auditable_processing_status(
            processing_status=processing_status,
            analyzed_at=analyzed_at,
            audit_event_count=audit_event_count,
        ),
        check_inv_007_no_duplicate_audit_records(
            call_record_count=call_record_count,
            ingestion_audit_count=ingestion_audit_count,
        ),
        check_inv_008_critical_violation_triggers_escalation(
            critical_violation_count=crit_findings,
            critical_invariant_failures=crit_invariants,
            escalation_record_count=escalation_record_count,
            processing_status=processing_status,
        ),
    ]
