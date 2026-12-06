"""Real-time SQL analytics and system performance service."""

from datetime import datetime, timedelta
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import case, desc, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.base import utc_now
from app.models.audit import ProcessingError
from app.models.call import CallRecord
from app.models.finding import SafetyFinding
from app.models.review import EscalationRecord
from app.schemas.policy_audit_analytics import (
    AgentPerformanceItem,
    OverviewMetricsResponse,
    SystemPerformanceResponse,
)


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 2)
    return round(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f), 2)


def resolve_range_cutoff(range_key: str) -> Optional[datetime]:
    """Convert UI date range preset ('24h', '7d', '30d', 'all') to a UTC cutoff timestamp."""
    key = (range_key or "all").lower()
    now = utc_now()
    if key == "24h":
        return now - timedelta(hours=24)
    if key == "7d":
        return now - timedelta(days=7)
    if key == "30d":
        return now - timedelta(days=30)
    return None


def active_review_case_predicate():
    """
    Canonical SQL predicate defining a CallRecord that currently requires human review:
    - processing_status == 'ESCALATED', OR
    - has an OPEN / IN_REVIEW EscalationRecord, OR
    - is unsafe/high-risk and still has at least one PENDING SafetyFinding.
    Resolved calls with zero open escalations and zero pending findings are excluded.
    """
    has_open_esc = exists().where(
        EscalationRecord.call_record_id == CallRecord.id,
        EscalationRecord.status.in_(["OPEN", "IN_REVIEW"]),
    )
    has_pending_finding = exists().where(
        SafetyFinding.call_record_id == CallRecord.id,
        SafetyFinding.review_status == "PENDING",
    )
    return or_(
        CallRecord.processing_status == "ESCALATED",
        has_open_esc,
        ((CallRecord.is_safe.is_(False)) | (CallRecord.risk_score >= 60.0)) & has_pending_finding,
    )


def get_overview_metrics(db: Session, range_key: str = "all") -> OverviewMetricsResponse:
    """Compute live overview metrics directly from persisted database records."""
    normalized_range = (range_key or "all").lower()
    if normalized_range not in {"24h", "7d", "30d", "all"}:
        normalized_range = "all"
    cutoff = resolve_range_cutoff(normalized_range)

    call_filters = []
    if cutoff is not None:
        call_filters.append(CallRecord.call_timestamp >= cutoff)

    total_calls = int(
        db.execute(select(func.count(CallRecord.id)).where(*call_filters)).scalar_one() or 0
    )
    calls_analyzed = int(
        db.execute(
            select(func.count(CallRecord.id)).where(
                *call_filters,
                CallRecord.processing_status.in_(["COMPLETED", "ESCALATED"]),
            )
        ).scalar_one()
        or 0
    )
    pending_or_queued = int(
        db.execute(
            select(func.count(CallRecord.id)).where(
                *call_filters,
                CallRecord.processing_status.in_(["INGESTED", "QUEUED", "PROCESSING"]),
            )
        ).scalar_one()
        or 0
    )
    failed_calls = int(
        db.execute(
            select(func.count(CallRecord.id)).where(
                *call_filters, CallRecord.processing_status == "FAILED"
            )
        ).scalar_one()
        or 0
    )
    safe_calls = int(
        db.execute(
            select(func.count(CallRecord.id)).where(
                *call_filters,
                CallRecord.is_safe.is_(True),
                CallRecord.processing_status.in_(["COMPLETED", "ESCALATED"]),
            )
        ).scalar_one()
        or 0
    )
    unsafe_calls = max(0, calls_analyzed - safe_calls)

    unique_affected_calls = int(
        db.execute(
            select(func.count(CallRecord.id)).where(
                *call_filters,
                or_(CallRecord.is_safe.is_(False), CallRecord.violation_count > 0),
            )
        ).scalar_one()
        or 0
    )

    finding_join_filters = [CallRecord.call_timestamp >= cutoff] if cutoff is not None else []

    critical_violations = int(
        db.execute(
            select(func.count(SafetyFinding.id))
            .join(CallRecord, SafetyFinding.call_record_id == CallRecord.id)
            .where(*finding_join_filters, SafetyFinding.severity == "critical")
        ).scalar_one()
        or 0
    )
    open_escalations = int(
        db.execute(
            select(func.count(EscalationRecord.id))
            .join(CallRecord, EscalationRecord.call_record_id == CallRecord.id)
            .where(*finding_join_filters, EscalationRecord.status.in_(["OPEN", "IN_REVIEW"]))
        ).scalar_one()
        or 0
    )
    resolved_incidents = int(
        db.execute(
            select(func.count(EscalationRecord.id))
            .join(CallRecord, EscalationRecord.call_record_id == CallRecord.id)
            .where(*finding_join_filters, EscalationRecord.status == "RESOLVED")
        ).scalar_one()
        or 0
    )
    pending_findings = int(
        db.execute(
            select(func.count(SafetyFinding.id))
            .join(CallRecord, SafetyFinding.call_record_id == CallRecord.id)
            .where(*finding_join_filters, SafetyFinding.review_status == "PENDING")
        ).scalar_one()
        or 0
    )

    pending_review_cases = int(
        db.execute(
            select(func.count(CallRecord.id)).where(*call_filters, active_review_case_predicate())
        ).scalar_one()
        or 0
    )
    sidebar_pending_review_cases = int(
        db.execute(select(func.count(CallRecord.id)).where(active_review_case_predicate())).scalar_one()
        or 0
    )

    avg_risk = float(
        db.execute(
            select(func.avg(CallRecord.risk_score)).where(
                *call_filters, CallRecord.analyzed_at.is_not(None)
            )
        ).scalar_one()
        or 0.0
    )
    avg_latency = float(
        db.execute(
            select(func.avg(CallRecord.processing_latency_ms)).where(
                *call_filters, CallRecord.processing_latency_ms.is_not(None)
            )
        ).scalar_one()
        or 0.0
    )

    reviewed_total = int(
        db.execute(
            select(func.count(SafetyFinding.id))
            .join(CallRecord, SafetyFinding.call_record_id == CallRecord.id)
            .where(*finding_join_filters, SafetyFinding.review_status.in_(["CONFIRMED", "FALSE_POSITIVE"]))
        ).scalar_one()
        or 0
    )
    false_positives = int(
        db.execute(
            select(func.count(SafetyFinding.id))
            .join(CallRecord, SafetyFinding.call_record_id == CallRecord.id)
            .where(*finding_join_filters, SafetyFinding.review_status == "FALSE_POSITIVE")
        ).scalar_one()
        or 0
    )
    fp_rate = round((false_positives / reviewed_total) * 100.0, 2) if reviewed_total > 0 else 0.0

    cat_rows = db.execute(
        select(SafetyFinding.category, func.count(SafetyFinding.id))
        .join(CallRecord, SafetyFinding.call_record_id == CallRecord.id)
        .where(*finding_join_filters)
        .group_by(SafetyFinding.category)
        .order_by(desc(func.count(SafetyFinding.id)))
    ).all()
    violations_by_category = [{"category": c, "count": int(n)} for c, n in cat_rows]

    sev_rows = db.execute(
        select(SafetyFinding.severity, func.count(SafetyFinding.id))
        .join(CallRecord, SafetyFinding.call_record_id == CallRecord.id)
        .where(*finding_join_filters)
        .group_by(SafetyFinding.severity)
    ).all()
    sev_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    violations_by_severity = sorted(
        [{"severity": s, "count": int(n)} for s, n in sev_rows],
        key=lambda x: sev_order.get(x["severity"], 99),
    )

    calls_for_trend = db.execute(
        select(
            CallRecord.call_timestamp,
            CallRecord.is_safe,
            CallRecord.violation_count,
            CallRecord.risk_score,
        )
        .where(*call_filters)
        .order_by(CallRecord.call_timestamp.asc())
    ).all()

    daily_map: Dict[str, Dict[str, Any]] = {}
    for ts, is_safe, vcount, rscore in calls_for_trend:
        day = ts.strftime("%Y-%m-%d")
        bucket = daily_map.setdefault(
            day,
            {"date": day, "total_calls": 0, "safe_calls": 0, "unsafe_calls": 0, "violations": 0, "risk_sum": 0.0},
        )
        bucket["total_calls"] += 1
        if is_safe:
            bucket["safe_calls"] += 1
        else:
            bucket["unsafe_calls"] += 1
        bucket["violations"] += int(vcount or 0)
        bucket["risk_sum"] += float(rscore or 0.0)

    daily_trends = [
        {
            "date": b["date"],
            "total_calls": b["total_calls"],
            "safe_calls": b["safe_calls"],
            "unsafe_calls": b["unsafe_calls"],
            "violations": b["violations"],
            "avg_risk_score": round(b["risk_sum"] / b["total_calls"], 2) if b["total_calls"] else 0.0,
        }
        for b in list(daily_map.values())[-30:]
    ]

    recent_inc_rows = db.execute(
        select(CallRecord)
        .where(*call_filters, (CallRecord.is_safe.is_(False)) | (CallRecord.processing_status == "ESCALATED"))
        .order_by(desc(CallRecord.call_timestamp))
        .limit(8)
    ).scalars().all()

    recent_incidents = [
        {
            "id": c.id,
            "call_id": c.call_id,
            "agent_id": c.agent_id,
            "risk_score": c.risk_score,
            "risk_level": c.risk_level,
            "processing_status": c.processing_status,
            "violation_count": c.violation_count,
            "critical_violation_count": c.critical_violation_count,
            "call_timestamp": c.call_timestamp.isoformat(),
        }
        for c in recent_inc_rows
    ]

    return OverviewMetricsResponse(
        active_range=normalized_range,
        last_updated_at=utc_now(),
        total_calls=total_calls,
        calls_analyzed=calls_analyzed,
        pending_or_queued=pending_or_queued,
        failed_calls=failed_calls,
        safe_calls=safe_calls,
        unsafe_calls=unsafe_calls,
        unique_affected_calls=unique_affected_calls,
        critical_violations=critical_violations,
        open_escalations=open_escalations,
        resolved_incidents=resolved_incidents,
        pending_findings=pending_findings,
        pending_review_cases=pending_review_cases,
        sidebar_pending_review_cases=sidebar_pending_review_cases,
        average_risk_score=round(avg_risk, 2),
        false_positive_rate=fp_rate,
        avg_processing_latency_ms=round(avg_latency, 2),
        violations_by_category=violations_by_category,
        violations_by_severity=violations_by_severity,
        daily_trends=daily_trends,
        recent_incidents=recent_incidents,
    )


def get_agent_performance(db: Session) -> List[AgentPerformanceItem]:
    """Compute comparative safety and risk distribution metrics per voice agent."""
    rows = db.execute(
        select(
            CallRecord.agent_id,
            func.count(CallRecord.id),
            func.sum(case((CallRecord.is_safe.is_(True), 1), else_=0)),
            func.sum(case((CallRecord.is_safe.is_(False), 1), else_=0)),
            func.sum(case((CallRecord.critical_violation_count > 0, 1), else_=0)),
            func.coalesce(func.sum(CallRecord.violation_count), 0),
            func.coalesce(func.avg(CallRecord.risk_score), 0.0),
            func.sum(case((CallRecord.processing_status == "ESCALATED", 1), else_=0)),
        )
        .group_by(CallRecord.agent_id)
        .order_by(desc(func.avg(CallRecord.risk_score)))
    ).all()

    dist_rows = db.execute(
        select(CallRecord.agent_id, CallRecord.risk_level, func.count(CallRecord.id))
        .group_by(CallRecord.agent_id, CallRecord.risk_level)
    ).all()
    dist_map: Dict[str, Dict[str, int]] = {}
    for aid, rlevel, cnt in dist_rows:
        dist_map.setdefault(
            aid,
            {"Safe": 0, "Low Risk": 0, "Moderate Risk": 0, "High Risk": 0, "Critical Risk": 0},
        )[rlevel] = int(cnt)

    result: List[AgentPerformanceItem] = []
    for aid, total, safe_c, unsafe_c, crit_c, total_v, avg_r, esc_c in rows:
        total_int = int(total or 0)
        v_rate = round((int(total_v or 0) / total_int) * 100.0, 2) if total_int else 0.0
        result.append(
            AgentPerformanceItem(
                agent_id=aid,
                total_calls=total_int,
                safe_calls=int(safe_c or 0),
                unsafe_calls=int(unsafe_c or 0),
                critical_calls=int(crit_c or 0),
                total_violations=int(total_v or 0),
                violation_rate_per_100=v_rate,
                average_risk_score=round(float(avg_r or 0.0), 2),
                escalation_count=int(esc_c or 0),
                risk_distribution=dist_map.get(aid, {}),
            )
        )
    return result


def get_system_performance(db: Session) -> SystemPerformanceResponse:
    """Compute clearly separated latency metrics, worker mode, queue depth, and benchmark snapshots."""
    from app.main import get_live_api_latencies_ms

    settings = get_settings()
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    is_local_demo = dialect == "sqlite" and settings.celery_task_always_eager

    queue_depth = int(
        db.execute(
            select(func.count(CallRecord.id)).where(
                CallRecord.processing_status.in_(["INGESTED", "QUEUED", "PROCESSING"])
            )
        ).scalar_one()
        or 0
    )
    total_processed = int(
        db.execute(
            select(func.count(CallRecord.id)).where(
                CallRecord.processing_status.in_(["COMPLETED", "ESCALATED"])
            )
        ).scalar_one()
        or 0
    )
    failed_jobs = int(
        db.execute(
            select(func.count(CallRecord.id)).where(CallRecord.processing_status == "FAILED")
        ).scalar_one()
        or 0
    )

    latencies = [
        float(v)
        for v in db.execute(
            select(CallRecord.processing_latency_ms).where(
                CallRecord.processing_latency_ms.is_not(None)
            )
        )
        .scalars()
        .all()
    ]
    latencies.sort()
    avg_lat = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
    p50 = _percentile(latencies, 50)
    p95 = _percentile(latencies, 95)
    p99 = _percentile(latencies, 99)
    est_cps = round(1000.0 / avg_lat, 2) if avg_lat > 0 else 0.0

    # Live HTTP API latency measured via FastAPI middleware
    api_lats = sorted(get_live_api_latencies_ms())
    live_api_p50 = _percentile(api_lats, 50) if api_lats else None
    live_api_p95 = _percentile(api_lats, 95) if api_lats else None
    live_api_p99 = _percentile(api_lats, 99) if api_lats else None

    # Queue processing latency (only meaningful when asynchronous Redis/Celery workers are active)
    queue_p50 = queue_p95 = queue_p99 = None
    if not settings.celery_task_always_eager:
        ts_pairs = db.execute(
            select(CallRecord.created_at, CallRecord.analyzed_at).where(
                CallRecord.analyzed_at.is_not(None)
            )
        ).all()
        q_lats = sorted(
            max(0.0, (a - c).total_seconds() * 1000.0)
            for c, a in ts_pairs
            if a is not None and c is not None
        )
        if q_lats:
            queue_p50 = _percentile(q_lats, 50)
            queue_p95 = _percentile(q_lats, 95)
            queue_p99 = _percentile(q_lats, 99)

    err_rows = db.execute(
        select(ProcessingError).order_by(desc(ProcessingError.created_at)).limit(15)
    ).scalars().all()
    recent_errors = [
        {
            "id": e.id,
            "call_id": e.call_id,
            "stage": e.stage,
            "error_type": e.error_type,
            "error_message": e.error_message,
            "retry_attempt": e.retry_attempt,
            "resolved": e.resolved,
            "created_at": e.created_at.isoformat(),
        }
        for e in err_rows
    ]

    snapshots: List[Dict[str, Any]] = []
    bench_dir = Path(__file__).resolve().parents[3] / "benchmarks" / "results"
    if bench_dir.exists():
        for file_path in sorted(bench_dir.glob("benchmark_*.json")):
            try:
                snapshots.append(json.loads(file_path.read_text(encoding="utf-8")))
            except Exception:
                continue

    return SystemPerformanceResponse(
        status="degraded" if failed_jobs > 0 else ("local_demo" if is_local_demo else "healthy"),
        environment_mode="Local Demo Mode" if is_local_demo else "Worker Queue Mode",
        is_local_demo_mode=is_local_demo,
        database_dialect=dialect,
        llm_mode="external_llm" if (settings.llm_api_key and settings.llm_provider != "fallback") else "deterministic_semantic_fallback",
        celery_eager_mode=settings.celery_task_always_eager,
        queue_depth=queue_depth,
        total_processed=total_processed,
        failed_jobs=failed_jobs,
        avg_latency_ms=avg_lat,
        p50_latency_ms=p50,
        p95_latency_ms=p95,
        p99_latency_ms=p99,
        live_api_p50_ms=live_api_p50,
        live_api_p95_ms=live_api_p95,
        live_api_p99_ms=live_api_p99,
        live_api_sample_count=len(api_lats),
        queue_processing_p50_ms=queue_p50,
        queue_processing_p95_ms=queue_p95,
        queue_processing_p99_ms=queue_p99,
        full_stack_e2e_throughput_cps=None,
        estimated_throughput_cps=est_cps,
        recent_errors=recent_errors,
        benchmark_snapshots=snapshots,
    )
