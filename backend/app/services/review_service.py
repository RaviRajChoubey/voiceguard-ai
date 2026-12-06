"""Human review and escalation workflow service preserving immutable AI history."""

from contextlib import nullcontext
import threading
from typing import List, Optional, Tuple

from sqlalchemy import desc, exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.rbac import Principal, Role
from app.database.base import utc_now
from app.models.auth import UserAccount
from app.models.call import CallRecord
from app.models.finding import SafetyFinding
from app.models.review import EscalationRecord, HumanReview
from app.schemas.policy_audit_analytics import EscalationResolveRequest, ReviewActionRequest
from app.services.analytics_service import active_review_case_predicate
from app.services.audit_service import append_audit_event


class DuplicateReviewError(Exception):
    """Raised when a reviewer submits an identical duplicate review or escalation transition."""


class InvalidEscalationTransitionError(DuplicateReviewError):
    """Raised when an escalation lifecycle transition is invalid (e.g., RESOLVED -> IN_REVIEW)."""


class EscalationAccessDeniedError(PermissionError):
    """Raised when a reviewer attempts to access or modify another reviewer's assigned case."""


class ReviewValidationError(Exception):
    """Raised when a review request violates workflow validation (e.g. missing notes or foreign findings)."""


_REVIEW_WRITE_LOCK = threading.Lock()

VALID_ESCALATION_TRANSITIONS = {
    "OPEN": {"IN_REVIEW", "RESOLVED"},
    "IN_REVIEW": {"RESOLVED"},
    "RESOLVED": set(),
}


def _dialect_name(db: Session) -> str:
    return db.bind.dialect.name if db.bind is not None else "sqlite"


def _workflow_lock(dialect: str):
    """Serialize in-process SQLite writes while letting PostgreSQL use native row-level locks."""
    return nullcontext() if dialect == "postgresql" else _REVIEW_WRITE_LOCK


def _lock_call_workflow(
    db: Session,
    call_record_id: str,
    dialect: str,
    *,
    lock_findings: bool = False,
) -> Tuple[Optional[CallRecord], List[EscalationRecord], List[SafetyFinding]]:
    """
    Acquire row locks in strict canonical order:
    CallRecord -> EscalationRecord (id ASC) -> SafetyFinding (id ASC)
    to guarantee deadlock freedom across concurrent review & escalation workflows.
    """
    call_stmt = select(CallRecord).where(CallRecord.id == call_record_id)
    if dialect == "postgresql":
        call_stmt = call_stmt.with_for_update()
    call = db.execute(call_stmt).scalar_one_or_none()
    if call is None:
        return None, [], []

    esc_stmt = (
        select(EscalationRecord)
        .where(EscalationRecord.call_record_id == call.id)
        .order_by(EscalationRecord.id.asc())
    )
    if dialect == "postgresql":
        esc_stmt = esc_stmt.with_for_update()
    escalations = list(db.execute(esc_stmt).scalars().all())

    findings: List[SafetyFinding] = []
    if lock_findings:
        finding_stmt = (
            select(SafetyFinding)
            .where(SafetyFinding.call_record_id == call.id)
            .order_by(SafetyFinding.id.asc())
        )
        if dialect == "postgresql":
            finding_stmt = finding_stmt.with_for_update()
        findings = list(db.execute(finding_stmt).scalars().all())

    return call, escalations, findings


def get_review_queue(
    db: Session,
    *,
    limit: int = 100,
    severity: Optional[str] = None,
    review_status: Optional[str] = None,
    agent_id: Optional[str] = None,
    principal: Optional[Principal] = None,
) -> List[CallRecord]:
    """
    Return prioritized calls for Human Review & Escalation Center.

    By default (`review_status` is None or 'ACTIVE'), returns exactly the active review
    cases matching `OverviewMetricsResponse.pending_review_cases`.
    Supports filtering by severity, agent_id, and review_status ('ACTIVE', 'RESOLVED', 'ALL').
    """
    stmt = select(CallRecord).options(
        selectinload(CallRecord.findings),
        selectinload(CallRecord.escalations),
        selectinload(CallRecord.reviews),
        selectinload(CallRecord.invariant_results),
    )

    status_mode = (review_status or "ACTIVE").upper()
    if status_mode == "ACTIVE":
        stmt = stmt.where(active_review_case_predicate())
    elif status_mode == "RESOLVED":
        stmt = stmt.where(
            exists().where(
                EscalationRecord.call_record_id == CallRecord.id,
                EscalationRecord.status == "RESOLVED",
            ),
            ~active_review_case_predicate(),
        )
    else:
        stmt = stmt.where(
            (CallRecord.processing_status == "ESCALATED")
            | (CallRecord.critical_violation_count > 0)
            | (CallRecord.risk_score >= 60.0)
        )

    if agent_id:
        stmt = stmt.where(CallRecord.agent_id == agent_id)
    if severity:
        sev = severity.lower()
        stmt = stmt.where(
            exists().where(
                SafetyFinding.call_record_id == CallRecord.id,
                SafetyFinding.severity == sev,
            )
        )
    if principal is not None and principal.role == Role.REVIEWER:
        allowed_ids = [principal.user_id, principal.username]
        stmt = stmt.where(
            ~exists().where(
                EscalationRecord.call_record_id == CallRecord.id,
                EscalationRecord.status.in_(["OPEN", "IN_REVIEW"]),
                EscalationRecord.assigned_reviewer_id.is_not(None),
                EscalationRecord.assigned_reviewer_id.notin_(allowed_ids),
            )
        )

    stmt = stmt.order_by(desc(CallRecord.risk_score), desc(CallRecord.call_timestamp)).limit(limit)
    return list(db.execute(stmt).scalars().all())


def get_recent_reviews(db: Session, limit: int = 50) -> List[HumanReview]:
    """Return chronological human review decisions newest first."""
    return list(
        db.execute(select(HumanReview).order_by(desc(HumanReview.created_at)).limit(limit))
        .scalars()
        .all()
    )


def submit_review_action(
    db: Session,
    call_record_id: str,
    req: ReviewActionRequest,
    *,
    principal: Optional[Principal] = None,
) -> HumanReview:
    """
    Record an append-only HumanReview decision.

    Original AI finding attributes (`original_severity`, `original_confidence`) remain untouched.
    Rejects duplicate identical transitions and missing false-positive explanations.
    """
    comment = (req.comment or "").strip()
    if req.decision == "FALSE_POSITIVE" and len(comment) < 3:
        raise ReviewValidationError(
            "A descriptive reason (at least 3 characters) is required when marking a finding as FALSE_POSITIVE."
        )

    effective_reviewer_id = req.reviewer_id
    effective_reviewer_name = req.reviewer_name
    if principal is not None and principal.role != Role.ADMIN:
        effective_reviewer_id = principal.user_id
        effective_reviewer_name = principal.full_name or principal.username

    dialect = _dialect_name(db)
    with _workflow_lock(dialect):
        try:
            call, escalations, findings = _lock_call_workflow(
                db,
                call_record_id,
                dialect,
                lock_findings=bool(req.finding_id or req.decision == "RESOLVED"),
            )
            if call is None:
                raise ValueError(f"Call record {call_record_id} not found")

            if principal is not None and principal.role == Role.REVIEWER:
                allowed_ids = {principal.user_id, principal.username}
                foreign_assigned = [
                    e
                    for e in escalations
                    if e.status in {"OPEN", "IN_REVIEW"}
                    and e.assigned_reviewer_id is not None
                    and e.assigned_reviewer_id not in allowed_ids
                ]
                if foreign_assigned:
                    raise EscalationAccessDeniedError(
                        "Forbidden: this call has an active escalation assigned to another reviewer."
                    )

            prev_status = call.processing_status
            finding: Optional[SafetyFinding] = None

            if req.finding_id:
                finding = next((f for f in findings if f.id == req.finding_id), None)
                if finding is None:
                    raise ValueError(f"Finding {req.finding_id} not found on call {call.call_id}")

                prev_status = finding.review_status
                if req.decision in {"CONFIRMED", "FALSE_POSITIVE"}:
                    upd = db.execute(
                        update(SafetyFinding)
                        .where(
                            SafetyFinding.id == finding.id,
                            SafetyFinding.review_status != req.decision,
                        )
                        .values(review_status=req.decision)
                    )
                    if upd.rowcount != 1:
                        raise DuplicateReviewError(
                            f"Finding {finding.id} is already marked as {req.decision}."
                        )
                    finding.review_status = req.decision

            resolved_esc_id: Optional[str] = None
            if req.decision == "ESCALATED":
                open_esc = next((e for e in escalations if e.status in {"OPEN", "IN_REVIEW"}), None)
                if call.processing_status == "ESCALATED" and open_esc is not None:
                    raise DuplicateReviewError(
                        f"Call {call.call_id} already has an open escalation."
                    )
                call.processing_status = "ESCALATED"
                if open_esc is None:
                    db.add(
                        EscalationRecord(
                            call_record_id=call.id,
                            reason=f"Human reviewer escalated: {comment}",
                            severity="critical",
                            status="OPEN",
                            triggered_by="HUMAN_REVIEWER",
                            assigned_to=req.reviewer_name,
                        )
                    )
            elif req.decision == "RESOLVED":
                open_escs = [e for e in escalations if e.status in {"OPEN", "IN_REVIEW"}]
                pending_findings = [f for f in findings if f.review_status == "PENDING"]
                if not open_escs and call.processing_status != "ESCALATED" and not pending_findings:
                    raise DuplicateReviewError(
                        f"Call {call.call_id} has already been resolved."
                    )
                resolved_now = utc_now()
                for esc in open_escs:
                    esc.status = "RESOLVED"
                    esc.resolved_at = resolved_now
                    esc.resolution_notes = comment
                    esc.assigned_to = effective_reviewer_name
                    if principal is not None and esc.assigned_reviewer_id is None and principal.role == Role.REVIEWER:
                        esc.assigned_reviewer_id = principal.user_id
                if len(open_escs) == 1:
                    resolved_esc_id = open_escs[0].id
                for pf in pending_findings:
                    pf.review_status = "CONFIRMED"
                if call.processing_status == "ESCALATED":
                    call.processing_status = "COMPLETED"

            new_status = finding.review_status if finding else call.processing_status

            review = HumanReview(
                call_record_id=call.id,
                finding_id=req.finding_id,
                escalation_id=resolved_esc_id,
                reviewer_id=effective_reviewer_id,
                reviewer_name=effective_reviewer_name,
                decision=req.decision,
                comment=comment,
                previous_status=prev_status,
                new_status=new_status,
            )
            db.add(review)
            db.flush()

            append_audit_event(
                db,
                event_type="HUMAN_REVIEW_RECORDED",
                entity_type="human_review",
                entity_id=review.id,
                call_id=call.call_id,
                actor=effective_reviewer_id,
                payload={
                    "reviewer_name": effective_reviewer_name,
                    "decision": req.decision,
                    "finding_id": req.finding_id,
                    "escalation_id": resolved_esc_id,
                    "previous_status": prev_status,
                    "new_status": new_status,
                    "comment": comment,
                },
            )
            db.commit()
            db.refresh(review)
            return review
        except IntegrityError as exc:
            db.rollback()
            raise DuplicateReviewError(
                f"Call {call_record_id} resolution conflicted with a concurrent update."
            ) from exc
        except Exception:
            db.rollback()
            raise


def resolve_escalation(
    db: Session,
    escalation_id: str,
    req: EscalationResolveRequest,
    *,
    principal: Optional[Principal] = None,
) -> EscalationRecord:
    """
    Atomically update an escalation to IN_REVIEW or RESOLVED with row locking,
    object-level assignment checks, lifecycle validation, finding synchronization, and audit logging.
    """
    reviewer_id = (req.reviewer_id or "").strip()
    reviewer_name = (req.reviewer_name or "").strip()
    if principal is not None and principal.role != Role.ADMIN:
        reviewer_id = principal.user_id
        reviewer_name = principal.full_name or principal.username

    resolution_notes = (req.resolution_notes or "").strip()
    if not reviewer_id or not reviewer_name:
        raise ReviewValidationError("Reviewer id and reviewer name must not be empty.")
    if not resolution_notes:
        raise ReviewValidationError("Resolution notes must not be empty.")
    if req.finding_ids is not None and req.action != "RESOLVED":
        raise ReviewValidationError("finding_ids may only be provided when action is RESOLVED.")

    dialect = _dialect_name(db)
    with _workflow_lock(dialect):
        try:
            # Discover parent call_record_id without acquiring an out-of-order lock first.
            call_record_id = db.execute(
                select(EscalationRecord.call_record_id).where(EscalationRecord.id == escalation_id)
            ).scalar_one_or_none()
            if call_record_id is None:
                raise ValueError(f"Escalation {escalation_id} not found")

            call, call_escalations, call_findings = _lock_call_workflow(
                db,
                call_record_id,
                dialect,
                lock_findings=(req.action == "RESOLVED"),
            )
            if call is None:
                raise ValueError(f"Escalation {escalation_id} not found")

            esc = next((e for e in call_escalations if e.id == escalation_id), None)
            if esc is None:
                raise ValueError(f"Escalation {escalation_id} not found")

            if principal is not None and principal.role == Role.REVIEWER:
                allowed_ids = {principal.user_id, principal.username}
                if esc.assigned_reviewer_id is not None and esc.assigned_reviewer_id not in allowed_ids:
                    raise EscalationAccessDeniedError(
                        f"Forbidden: escalation {escalation_id} is assigned to another reviewer."
                    )

            prev_status = esc.status
            if prev_status == req.action:
                raise DuplicateReviewError(
                    f"Escalation {escalation_id} is already in status {req.action}."
                )
            allowed_next = VALID_ESCALATION_TRANSITIONS.get(prev_status, set())
            if req.action not in allowed_next:
                raise InvalidEscalationTransitionError(
                    f"Cannot transition escalation {escalation_id} from {prev_status} to {req.action}."
                )

            resolved_finding_ids: List[str] = []
            remaining_active_escs = [
                e for e in call_escalations if e.id != esc.id and e.status in {"OPEN", "IN_REVIEW"}
            ]
            resolved_at = utc_now() if req.action == "RESOLVED" else None

            if req.action == "RESOLVED":
                if req.finding_ids is not None:
                    finding_map = {f.id: f for f in call_findings}
                    requested_ids = list(dict.fromkeys(fid.strip() for fid in req.finding_ids if fid and fid.strip()))
                    missing_ids = [fid for fid in requested_ids if fid not in finding_map]
                    if missing_ids:
                        raise ReviewValidationError(
                            f"Finding(s) {missing_ids} do not belong to call {call.call_id}."
                        )
                    for fid in requested_ids:
                        finding = finding_map[fid]
                        if finding.review_status == "PENDING":
                            finding.review_status = "CONFIRMED"
                            resolved_finding_ids.append(finding.id)
                elif not remaining_active_escs:
                    for finding in call_findings:
                        if finding.review_status == "PENDING":
                            finding.review_status = "CONFIRMED"
                            resolved_finding_ids.append(finding.id)

            update_values = {
                "status": req.action,
                "assigned_to": reviewer_name,
                "resolution_notes": resolution_notes,
            }
            if principal is not None and esc.assigned_reviewer_id is None and principal.role == Role.REVIEWER:
                update_values["assigned_reviewer_id"] = principal.user_id
            if resolved_at is not None:
                update_values["resolved_at"] = resolved_at

            guard = db.execute(
                update(EscalationRecord)
                .where(
                    EscalationRecord.id == esc.id,
                    EscalationRecord.status == prev_status,
                )
                .values(**update_values)
                .execution_options(synchronize_session=False)
            )
            if guard.rowcount != 1:
                raise DuplicateReviewError(
                    f"Escalation {escalation_id} was already modified by another reviewer."
                )

            esc.status = req.action
            esc.assigned_to = reviewer_name
            if "assigned_reviewer_id" in update_values:
                esc.assigned_reviewer_id = update_values["assigned_reviewer_id"]
            esc.resolution_notes = resolution_notes
            if resolved_at is not None:
                esc.resolved_at = resolved_at
                if not remaining_active_escs and call.processing_status == "ESCALATED":
                    call.processing_status = "COMPLETED"

            review_entry = HumanReview(
                call_record_id=call.id,
                finding_id=None,
                escalation_id=esc.id,
                reviewer_id=reviewer_id,
                reviewer_name=reviewer_name,
                decision="RESOLVED" if req.action == "RESOLVED" else "CONFIRMED",
                comment=resolution_notes,
                previous_status=prev_status,
                new_status=esc.status,
            )
            db.add(review_entry)
            db.flush()

            append_audit_event(
                db,
                event_type="ESCALATION_UPDATED",
                entity_type="escalation_record",
                entity_id=esc.id,
                call_id=call.call_id,
                actor=reviewer_id,
                payload={
                    "previous_status": prev_status,
                    "new_status": esc.status,
                    "notes": resolution_notes,
                    "resolved_finding_ids": resolved_finding_ids,
                    "remaining_active_escalations": len(remaining_active_escs),
                },
            )
            db.commit()
            db.refresh(esc)
            return esc
        except IntegrityError as exc:
            db.rollback()
            raise DuplicateReviewError(
                f"Escalation {escalation_id} resolution conflicted with a concurrent update."
            ) from exc
        except Exception:
            db.rollback()
            raise


def assign_escalation(
    db: Session,
    escalation_id: str,
    target_user_id: str,
    *,
    actor: str,
) -> EscalationRecord:
    """Assign an active escalation to a specific REVIEWER or ADMIN account."""
    dialect = _dialect_name(db)
    with _workflow_lock(dialect):
        try:
            target_user = db.execute(
                select(UserAccount).where(UserAccount.id == target_user_id)
            ).scalar_one_or_none()
            if target_user is None or not target_user.is_active:
                raise ValueError(f"Active user {target_user_id} not found")
            if target_user.role not in {Role.ADMIN.value, Role.REVIEWER.value}:
                raise ReviewValidationError(
                    f"User {target_user.username} with role {target_user.role} cannot be assigned escalations."
                )

            call_record_id = db.execute(
                select(EscalationRecord.call_record_id).where(EscalationRecord.id == escalation_id)
            ).scalar_one_or_none()
            if call_record_id is None:
                raise ValueError(f"Escalation {escalation_id} not found")

            call, call_escalations, _ = _lock_call_workflow(db, call_record_id, dialect)
            if call is None:
                raise ValueError(f"Escalation {escalation_id} not found")

            esc = next((e for e in call_escalations if e.id == escalation_id), None)
            if esc is None:
                raise ValueError(f"Escalation {escalation_id} not found")
            if esc.status == "RESOLVED":
                raise DuplicateReviewError(f"Escalation {escalation_id} is already RESOLVED.")

            prev_assignee = esc.assigned_reviewer_id
            esc.assigned_reviewer_id = target_user.id
            esc.assigned_to = target_user.full_name
            append_audit_event(
                db,
                event_type="ESCALATION_ASSIGNED",
                entity_type="escalation_record",
                entity_id=esc.id,
                call_id=call.call_id,
                actor=actor,
                payload={
                    "previous_reviewer_id": prev_assignee,
                    "assigned_reviewer_id": target_user.id,
                    "assigned_username": target_user.username,
                },
            )
            db.commit()
            db.refresh(esc)
            return esc
        except Exception:
            db.rollback()
            raise
