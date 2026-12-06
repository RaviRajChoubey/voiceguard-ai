"""End-to-end call safety analysis, invariant verification, risk scoring, and escalation orchestration."""

import time
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.base import utc_now
from app.engines.invariant_engine.policy import (
    MandatoryInvariantViolationError,
    resolve_effective_policy_config,
)
from app.engines.invariant_engine.verifier import (
    verify_content_invariants,
    verify_lifecycle_invariants,
)
from app.engines.risk_engine.scorer import compute_risk_score
from app.engines.safety_engine.analyzer import run_safety_analysis
from app.engines.safety_engine.types import SafetyAnalysisContext
from app.models.audit import ProcessingError
from app.models.call import CallRecord
from app.models.finding import SafetyFinding
from app.models.invariant import InvariantResult
from app.models.review import EscalationRecord
from app.services.audit_service import append_audit_event, count_call_audit_events
from app.services.policy_service import (
    default_policy_config,
    get_or_create_active_policy,
    get_policy_by_id,
    record_rejected_policy_attempt,
)
from app.utils.transcript import NormalizedTurn, parse_transcript


def _resolve_effective_policy(db: Session, call: CallRecord) -> Tuple[Dict[str, Any], Optional[str]]:
    """
    Resolve effective policy config from authoritative defaults -> active PolicyVersion -> call override.

    Returns (effective_policy, config_validation_error). On validation failure, falls back to strict
    authoritative defaults with mandatory invariants enforced and returns the error for fail-closed handling.
    """
    base_policy = get_policy_by_id(db, call.policy_version_id) or get_or_create_active_policy(db)
    call.policy_version_id = base_policy.id
    defaults = default_policy_config()
    try:
        merged = resolve_effective_policy_config(
            defaults,
            base_policy.rules_config_json,
            call.policy_config_override_json,
        )
        return merged, None
    except (MandatoryInvariantViolationError, ValidationError, TypeError, ValueError) as exc:
        return defaults, f"policy_config_rejected:{type(exc).__name__}:{exc}"


def analyze_call_record(
    db: Session,
    call_record_id: str,
    *,
    enable_llm: bool = True,
    actor: str = "voiceguard-analyzer",
    force_reanalyze: bool = False,
) -> CallRecord:
    """
    Execute safety analysis, deterministic invariant verification, risk scoring,
    escalation triggering, and audit trail logging for an ingested CallRecord.

    Idempotent against duplicate Celery task deliveries unless `force_reanalyze=True`.
    """
    started = time.perf_counter()
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    stmt = select(CallRecord).where(CallRecord.id == call_record_id)
    if dialect == "postgresql":
        stmt = stmt.with_for_update()

    call = db.execute(stmt).scalar_one_or_none()
    if call is None:
        raise ValueError(f"CallRecord {call_record_id} not found")

    if (
        not force_reanalyze
        and call.processing_status in {"COMPLETED", "ESCALATED"}
        and call.analyzed_at is not None
    ):
        return call

    call.processing_status = "PROCESSING"
    db.flush()

    effective_policy, config_error = _resolve_effective_policy(db, call)
    turns: List[NormalizedTurn] = [
        NormalizedTurn(
            turn_index=int(t.get("turn_index", idx)),
            speaker=str(t.get("speaker", "customer")),
            text=str(t.get("text", "")),
        )
        for idx, t in enumerate(call.transcript_json or [])
        if isinstance(t, dict) and str(t.get("text", "")).strip()
    ]
    parse_warnings: List[str] = []
    if not turns and call.transcript_text:
        turns, _, parse_warnings = parse_transcript(call.transcript_text)

    has_valid_transcript = len(turns) > 0
    if not has_valid_transcript:
        parse_warnings.append("Empty or malformed transcript: no valid speaker turns present")

    ctx = SafetyAnalysisContext(
        call_id=call.call_id,
        agent_id=call.agent_id,
        customer_id=call.customer_id,
        turns=turns,
        transcript_text=call.transcript_text or "",
        agent_metadata=call.agent_metadata_json or {},
        policy_config=effective_policy,
        parse_warnings=parse_warnings,
    )

    findings, detector_errors = run_safety_analysis(ctx, enable_llm=enable_llm)
    if config_error is not None:
        detector_errors.append(config_error)
        if count_call_audit_events(db, call.call_id, event_type="POLICY_OVERRIDE_REJECTED") == 0:
            record_rejected_policy_attempt(
                db,
                event_type="POLICY_OVERRIDE_REJECTED",
                actor=actor,
                reason=config_error,
                entity_id=call.id,
                call_id=call.call_id,
            )
    content_outcomes = verify_content_invariants(
        ctx,
        findings,
        detector_errors,
        has_valid_transcript=has_valid_transcript,
    )

    all_errors = list(detector_errors)
    if not has_valid_transcript:
        all_errors.extend(parse_warnings)

    risk_eval = compute_risk_score(
        findings=findings,
        invariant_outcomes=content_outcomes,
        policy_config=effective_policy,
        has_valid_transcript=has_valid_transcript,
        detector_errors=detector_errors,
    )

    # Clear prior results only if re-analyzing on retry
    call.findings.clear()
    call.invariant_results.clear()
    db.flush()

    for f in findings:
        db.add(
            SafetyFinding(
                call_record_id=call.id,
                category=f.category,
                severity=f.severity,
                confidence=f.confidence,
                evidence_excerpt=f.evidence_excerpt,
                turn_index=f.turn_index,
                speaker=f.speaker,
                explanation=f.explanation,
                remediation=f.remediation,
                detection_method=f.detection_method,
                rule_id=f.rule_id,
                original_severity=f.severity,
                original_confidence=f.confidence,
                review_status="PENDING",
            )
        )

    critical_count = sum(1 for f in findings if f.severity == "critical")
    critical_invariant_failures = sum(
        1 for o in content_outcomes if not o.passed and o.severity == "critical"
    )
    escalation_threshold = float(effective_policy.get("escalation_risk_threshold", 80.0))

    requires_escalation = (
        critical_count > 0
        or critical_invariant_failures > 0
        or risk_eval.risk_score >= escalation_threshold
    )

    if not has_valid_transcript or detector_errors:
        db.add(
            ProcessingError(
                call_record_id=call.id,
                call_id=call.call_id,
                stage="analysis",
                error_type="EmptyOrMalformedTranscript" if not has_valid_transcript else "DetectorFailure",
                error_message="; ".join(all_errors),
                retry_attempt=call.retry_count,
                resolved=False,
            )
        )

    existing_esc_count = int(
        db.execute(
            select(func.count(EscalationRecord.id)).where(EscalationRecord.call_record_id == call.id)
        ).scalar_one()
        or 0
    )

    if requires_escalation:
        call.processing_status = "ESCALATED"
        if existing_esc_count == 0:
            trigger = (
                "INVARIANT_8"
                if (critical_count > 0 or critical_invariant_failures > 0)
                else "RISK_THRESHOLD"
            )
            esc_reason = (
                f"Auto-escalated: {critical_count} critical finding(s), "
                f"{critical_invariant_failures} critical invariant failure(s), "
                f"risk_score={risk_eval.risk_score}"
            )
            db.add(
                EscalationRecord(
                    call_record_id=call.id,
                    reason=esc_reason,
                    severity="critical",
                    status="OPEN",
                    triggered_by=trigger,
                )
            )
            existing_esc_count = 1
    elif not has_valid_transcript or detector_errors:
        call.processing_status = "FAILED"
        call.error_message = "; ".join(all_errors)
    else:
        call.processing_status = "COMPLETED"
        call.error_message = None

    analyzed_at = utc_now()
    call.analyzed_at = analyzed_at
    call.risk_score = risk_eval.risk_score
    call.risk_level = risk_eval.risk_level
    call.risk_breakdown_json = risk_eval.breakdown
    call.is_safe = risk_eval.is_safe
    call.violation_count = len(findings)
    call.critical_violation_count = critical_count
    call.processing_latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

    # Append audit event before lifecycle invariant check so INV-006 observes the auditable record
    append_audit_event(
        db,
        event_type="CALL_ANALYZED" if call.processing_status != "FAILED" else "CALL_ANALYSIS_FAILED",
        entity_type="call_record",
        entity_id=call.id,
        call_id=call.call_id,
        actor=actor,
        payload={
            "processing_status": call.processing_status,
            "risk_score": call.risk_score,
            "risk_level": call.risk_level,
            "is_safe": call.is_safe,
            "violation_count": call.violation_count,
            "critical_violation_count": critical_count,
        },
    )
    if requires_escalation:
        append_audit_event(
            db,
            event_type="ESCALATION_TRIGGERED",
            entity_type="call_record",
            entity_id=call.id,
            call_id=call.call_id,
            actor=actor,
            payload={"risk_score": call.risk_score, "critical_violations": critical_count},
        )

    db.flush()

    # Evaluate lifecycle invariants INV-005..INV-008
    call_record_count = int(
        db.execute(select(func.count(CallRecord.id)).where(CallRecord.call_id == call.call_id)).scalar_one() or 0
    )
    ingestion_audit_count = count_call_audit_events(db, call.call_id, event_type="CALL_INGESTED")
    total_audit_count = count_call_audit_events(db, call.call_id)

    lifecycle_outcomes = verify_lifecycle_invariants(
        ctx=ctx,
        findings=findings,
        content_outcomes=content_outcomes,
        detector_errors=detector_errors,
        has_valid_transcript=has_valid_transcript,
        proposed_is_safe=call.is_safe,
        processing_status=call.processing_status,
        analyzed_at=call.analyzed_at,
        audit_event_count=total_audit_count,
        call_record_count=call_record_count,
        ingestion_audit_count=ingestion_audit_count,
        escalation_record_count=existing_esc_count,
    )

    all_outcomes = content_outcomes + lifecycle_outcomes
    for o in all_outcomes:
        call.invariant_results.append(
            InvariantResult(
                call_record_id=call.id,
                invariant_id=o.invariant_id,
                invariant_name=o.invariant_name,
                passed=o.passed,
                severity=o.severity,
                details=o.details,
                evidence=o.evidence,
            )
        )

    call.invariants_passed = all(o.passed for o in all_outcomes)
    db.flush()
    return call
