"""System performance, queue depth, worker health, and benchmark snapshots."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission
from app.core.security import require_permission
from app.database.session import get_db
from app.schemas.policy_audit_analytics import SystemPerformanceResponse
from app.services.analytics_service import get_system_performance

router = APIRouter(
    prefix="/system",
    tags=["System"],
    dependencies=[
        Depends(rate_limit_dependency("calls_read")),
        Depends(require_permission(Permission.SYSTEM_READ)),
    ],
)


@router.get("/performance", response_model=SystemPerformanceResponse)
def system_performance(db: Session = Depends(get_db)):
    """Return throughput, latency percentiles (p50/p95/p99), queue depth, and error diagnostics."""
    return get_system_performance(db)
