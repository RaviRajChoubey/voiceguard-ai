"""Compliance reporting summary and CSV export endpoints."""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission, Principal
from app.core.security import require_permission
from app.database.session import get_db
from app.services.report_service import build_compliance_summary, export_calls_csv

router = APIRouter(
    prefix="/reports",
    tags=["Reports"],
)


@router.get("/summary", dependencies=[Depends(rate_limit_dependency("reports_read"))])
def compliance_summary(
    start_date: Optional[datetime] = Query(default=None),
    end_date: Optional[datetime] = Query(default=None),
    agent_id: Optional[str] = Query(default=None),
    risk_level: Optional[str] = Query(default=None),
    _principal: Principal = Depends(require_permission(Permission.REPORTS_READ)),
    db: Session = Depends(get_db),
):
    """Return compliance summary metrics and preview rows for the filtered window."""
    return build_compliance_summary(
        db,
        start_date=start_date,
        end_date=end_date,
        agent_id=agent_id,
        risk_level=risk_level,
    )


@router.get("/export", dependencies=[Depends(rate_limit_dependency("reports_export"))])
def export_compliance_csv(
    start_date: Optional[datetime] = Query(default=None),
    end_date: Optional[datetime] = Query(default=None),
    agent_id: Optional[str] = Query(default=None),
    risk_level: Optional[str] = Query(default=None),
    _principal: Principal = Depends(require_permission(Permission.REPORTS_EXPORT)),
    db: Session = Depends(get_db),
):
    """Download filtered compliance records as a CSV attachment."""
    csv_payload = export_calls_csv(
        db,
        start_date=start_date,
        end_date=end_date,
        agent_id=agent_id,
        risk_level=risk_level,
    )
    return Response(
        content=csv_payload,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=voiceguard_compliance_report.csv"},
    )
