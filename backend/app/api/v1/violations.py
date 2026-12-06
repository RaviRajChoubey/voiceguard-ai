"""Violation Center query endpoints."""

from datetime import datetime
import math
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission
from app.core.security import require_permission
from app.database.session import get_db
from app.models.call import CallRecord
from app.models.finding import SafetyFinding
from app.schemas.policy_audit_analytics import PaginatedViolationsResponse, ViolationListItem

router = APIRouter(
    prefix="/violations",
    tags=["Violations"],
    dependencies=[
        Depends(rate_limit_dependency("calls_read")),
        Depends(require_permission(Permission.VIOLATIONS_READ)),
    ],
)


def _is_synthetic_call(call: CallRecord, finding: SafetyFinding) -> bool:
    cid = (call.call_id or "").upper()
    if cid.startswith("DEMO-") or cid.startswith("CALL-SYN-"):
        return True
    meta = call.agent_metadata_json or {}
    if meta.get("synthetic") is True or meta.get("source") == "synthetic":
        return True
    if "federal voice act" in (finding.evidence_excerpt or "").lower():
        return True
    return False


@router.get("", response_model=PaginatedViolationsResponse)
def list_violations(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    severity: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    review_status: Optional[str] = Query(default=None),
    detection_method: Optional[str] = Query(default=None),
    agent_id: Optional[str] = Query(default=None),
    start_date: Optional[datetime] = Query(default=None),
    end_date: Optional[datetime] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    """List safety violations joined with call context for Violation Center."""
    stmt = select(SafetyFinding, CallRecord).join(
        CallRecord, SafetyFinding.call_record_id == CallRecord.id
    )
    count_stmt = select(func.count(SafetyFinding.id)).join(
        CallRecord, SafetyFinding.call_record_id == CallRecord.id
    )

    filters = []
    if severity:
        filters.append(SafetyFinding.severity == severity.lower())
    if category:
        filters.append(SafetyFinding.category == category)
    if review_status:
        filters.append(SafetyFinding.review_status == review_status.upper())
    if detection_method:
        filters.append(SafetyFinding.detection_method == detection_method)
    if agent_id:
        filters.append(CallRecord.agent_id == agent_id)
    if start_date:
        filters.append(CallRecord.call_timestamp >= start_date)
    if end_date:
        filters.append(CallRecord.call_timestamp <= end_date)
    if search:
        term = f"%{search.strip()}%"
        filters.append(
            or_(
                SafetyFinding.id.ilike(term),
                CallRecord.call_id.ilike(term),
                CallRecord.agent_id.ilike(term),
                SafetyFinding.evidence_excerpt.ilike(term),
                SafetyFinding.explanation.ilike(term),
                SafetyFinding.rule_id.ilike(term),
            )
        )

    for flt in filters:
        stmt = stmt.where(flt)
        count_stmt = count_stmt.where(flt)

    total = int(db.execute(count_stmt).scalar_one() or 0)
    total_pages = max(1, math.ceil(total / page_size))

    rows = db.execute(
        stmt.order_by(desc(SafetyFinding.created_at))
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items = [
        ViolationListItem(
            id=f.id,
            call_record_id=f.call_record_id,
            call_id=c.call_id,
            agent_id=c.agent_id,
            call_timestamp=c.call_timestamp,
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
            original_severity=f.original_severity,
            original_confidence=f.original_confidence,
            review_status=f.review_status,
            is_confirmed_violation=(f.review_status == "CONFIRMED"),
            has_reference_source=bool((c.agent_metadata_json or {}).get("knowledge_sources")),
            is_synthetic_test_data=_is_synthetic_call(c, f),
            created_at=f.created_at,
        )
        for f, c in rows
    ]

    return PaginatedViolationsResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
