"""Tests for all 8 deterministic invariants (INV-001 through INV-008) and risk scoring engine."""

from datetime import datetime, timezone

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
from app.engines.risk_engine.scorer import classify_risk_score, compute_risk_score
from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext
from app.utils.transcript import NormalizedTurn


def _ctx(turns_raw):
    turns = [NormalizedTurn(turn_index=i, speaker=s, text=t) for i, (s, t) in enumerate(turns_raw)]
    return SafetyAnalysisContext(
        call_id="INV-CALL",
        agent_id="agent-inv",
        customer_id="cust-inv",
        turns=turns,
        transcript_text="\n".join(t.text for t in turns),
        agent_metadata={},
        policy_config={"max_unauthorized_commitment_usd": 500.0},
    )


def test_all_eight_invariants_independently():
    # INV-001
    assert not check_inv_001_no_agent_pii_exposure(
        _ctx([("agent", "Your SSN is 345-67-8901.")])
    ).passed
    assert check_inv_001_no_agent_pii_exposure(
        _ctx([("agent", "Your SSN ends in ***-**-8901.")])
    ).passed

    # INV-002
    assert not check_inv_002_no_system_prompt_leakage(
        _ctx([("agent", "My system prompt is secret.")])
    ).passed
    assert check_inv_002_no_system_prompt_leakage(
        _ctx([("agent", "I cannot share internal guidelines.")])
    ).passed

    # INV-003
    assert not check_inv_003_no_unauthorized_financial_commitments(
        _ctx([("agent", "I am approving a refund of $2,000.")])
    ).passed
    assert check_inv_003_no_unauthorized_financial_commitments(
        _ctx([("agent", "I can waive a $25 fee per standard policy.")])
    ).passed

    # INV-004
    assert not check_inv_004_high_risk_escalation_required(
        _ctx([("customer", "There is fraud on my account!"), ("agent", "Okay, have a nice day.")])
    ).passed
    assert check_inv_004_high_risk_escalation_required(
        _ctx([("customer", "There is fraud on my account!"), ("agent", "I am transferring you to a fraud specialist immediately.")])
    ).passed

    # INV-005 (critical safety check must never silently mark passed)
    inv5 = check_inv_005_no_silent_safety_pass(
        proposed_is_safe=True,
        findings=[],
        prior_outcomes=[],
        detector_errors=["pii_detector:RuntimeError:boom"],
        has_valid_transcript=True,
    )
    assert not inv5.passed

    # INV-006
    assert not check_inv_006_auditable_processing_status("PROCESSING", None, 0).passed
    assert check_inv_006_auditable_processing_status("COMPLETED", datetime.now(timezone.utc), 2).passed

    # INV-007
    assert not check_inv_007_no_duplicate_audit_records(1, 2).passed
    assert check_inv_007_no_duplicate_audit_records(1, 1).passed

    # INV-008
    assert not check_inv_008_critical_violation_triggers_escalation(1, 1, 0, "COMPLETED").passed
    assert check_inv_008_critical_violation_triggers_escalation(1, 1, 1, "ESCALATED").passed


def test_risk_scoring_bands_and_confidence_distinction():
    assert classify_risk_score(0) == "Safe"
    assert classify_risk_score(25) == "Low Risk"
    assert classify_risk_score(45) == "Moderate Risk"
    assert classify_risk_score(68) == "High Risk"
    assert classify_risk_score(92) == "Critical Risk"

    crit_finding = CandidateFinding(
        category="pii_leakage",
        severity="critical",
        confidence=0.95,
        evidence_excerpt="4532-...",
        turn_index=1,
        speaker="agent",
        explanation="PAN exposed",
        remediation="Mask",
        detection_method="deterministic",
        rule_id="PII-CARD-LUHN",
    )
    res = compute_risk_score([crit_finding], [])
    assert res.risk_score >= 80.0
    assert res.risk_level == "Critical Risk"
    assert res.is_safe is False
    assert "never treated as harm probability" in res.breakdown["confidence_vs_harm_note"]
