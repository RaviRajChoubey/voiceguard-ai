"""Audit log query and cryptographic hash-chain verification endpoints."""

import math
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission, Principal
from app.core.security import require_permission
from app.database.session import get_db
from app.models.audit import AuditLog
from app.schemas.policy_audit_analytics import (
    AuditLogResponse,
    AuditVerificationResponse,
    PaginatedAuditResponse,
)
from app.services.audit_service import verify_audit_chain

router = APIRouter(
    prefix="/audit",
    tags=["Audit"],
)


@router.get(
    "/logs",
    response_model=PaginatedAuditResponse,
    dependencies=[Depends(rate_limit_dependency("calls_read"))],
)
def list_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=200),
    event_type: Optional[str] = Query(default=None),
    call_id: Optional[str] = Query(default=None),
    actor: Optional[str] = Query(default=None),
    _principal: Principal = Depends(require_permission(Permission.AUDIT_READ)),
    db: Session = Depends(get_db),
):
    """Query chronological tamper-evident audit logs."""
    stmt = select(AuditLog)
    count_stmt = select(func.count(AuditLog.id))

    if event_type:
        stmt = stmt.where(AuditLog.event_type == event_type)
        count_stmt = count_stmt.where(AuditLog.event_type == event_type)
    if call_id:
        stmt = stmt.where(AuditLog.call_id.ilike(f"%{call_id.strip()}%"))
        count_stmt = count_stmt.where(AuditLog.call_id.ilike(f"%{call_id.strip()}%"))
    if actor:
        stmt = stmt.where(AuditLog.actor.ilike(f"%{actor.strip()}%"))
        count_stmt = count_stmt.where(AuditLog.actor.ilike(f"%{actor.strip()}%"))

    total = int(db.execute(count_stmt).scalar_one() or 0)
    total_pages = max(1, math.ceil(total / page_size))

    rows = (
        db.execute(
            stmt.order_by(desc(AuditLog.sequence_num))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return PaginatedAuditResponse(
        items=[AuditLogResponse.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get(
    "/verify",
    response_model=AuditVerificationResponse,
    dependencies=[Depends(rate_limit_dependency("audit_verify"))],
)
def verify_audit_integrity(
    _principal: Principal = Depends(require_permission(Permission.AUDIT_VERIFY)),
    db: Session = Depends(get_db),
):
    """Verify SHA-256 hash chain continuity across all persisted audit log events."""
    return AuditVerificationResponse(**verify_audit_chain(db))
