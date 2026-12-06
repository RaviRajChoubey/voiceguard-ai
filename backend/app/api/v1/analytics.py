"""Overview and agent-wise safety analytics endpoints."""

from typing import List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission
from app.core.security import require_permission
from app.database.session import get_db
from app.schemas.policy_audit_analytics import AgentPerformanceItem, OverviewMetricsResponse
from app.services.analytics_service import get_agent_performance, get_overview_metrics

router = APIRouter(
    prefix="/analytics",
    tags=["Analytics"],
    dependencies=[
        Depends(rate_limit_dependency("analytics_read")),
        Depends(require_permission(Permission.ANALYTICS_READ)),
    ],
)


@router.get("/overview", response_model=OverviewMetricsResponse)
def overview_metrics(
    range: str = Query(default="all", pattern="^(24h|7d|30d|all)$"),
    db: Session = Depends(get_db),
):
    """Return real-time safety overview KPIs, trends, and recent critical incidents."""
    return get_overview_metrics(db, range_key=range)


@router.get("/agents", response_model=List[AgentPerformanceItem])
def agent_performance_metrics(db: Session = Depends(get_db)):
    """Return comparative per-agent safety and risk distribution metrics."""
    return get_agent_performance(db)
