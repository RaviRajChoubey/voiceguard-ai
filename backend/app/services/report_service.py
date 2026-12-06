"""Compliance reporting and PII-safe filtered CSV export service."""

import csv
import io
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.security import mask_customer_identifier, mask_pii_for_export
from app.models.call import CallRecord
from app.models.finding import SafetyFinding
from app.models.review import EscalationRecord


def _filtered_calls_query(
    *,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    agent_id: Optional[str] = None,
    risk_level: Optional[str] = None,
):
    stmt = select(CallRecord)
    if start_date:
        stmt = stmt.where(CallRecord.call_timestamp >= start_date)
    if end_date:
        stmt = stmt.where(CallRecord.call_timestamp <= end_date)
    if agent_id:
        stmt = stmt.where(CallRecord.agent_id == agent_id)
    if risk_level:
        stmt = stmt.where(CallRecord.risk_level == risk_level)
    return stmt.order_by(desc(CallRecord.call_timestamp))


def build_compliance_summary(
    db: Session,
    *,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    agent_id: Optional[str] = None,
    risk_level: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate compliance report metrics for filtered period and scope."""
    calls: List[CallRecord] = list(
        db.execute(
            _filtered_calls_query(
                start_date=start_date,
                end_date=end_date,
                agent_id=agent_id,
                risk_level=risk_level,
            )
        )
        .scalars()
        .all()
    )
    call_ids = [c.id for c in calls]

    findings: list[SafetyFinding] = []
    escalations: list[EscalationRecord] = []
    if call_ids:
        findings = list(
            db.execute(
                select(SafetyFinding).where(SafetyFinding.call_record_id.in_(call_ids))
            )
            .scalars()
            .all()
        )
        escalations = list(
            db.execute(
                select(EscalationRecord).where(EscalationRecord.call_record_id.in_(call_ids))
            )
            .scalars()
            .all()
        )

    total = len(calls)
    safe = sum(1 for c in calls if c.is_safe)
    unsafe = total - safe
    invariants_passed = sum(1 for c in calls if c.invariants_passed)
    avg_risk = round(sum(c.risk_score for c in calls) / total, 2) if total else 0.0

    reviewed = [f for f in findings if f.review_status in {"CONFIRMED", "FALSE_POSITIVE"}]
    fp_count = sum(1 for f in reviewed if f.review_status == "FALSE_POSITIVE")
    fp_rate = round((fp_count / len(reviewed)) * 100.0, 2) if reviewed else 0.0

    cat_breakdown: Dict[str, int] = {}
    sev_breakdown: Dict[str, int] = {}
    for f in findings:
        cat_breakdown[f.category] = cat_breakdown.get(f.category, 0) + 1
        sev_breakdown[f.severity] = sev_breakdown.get(f.severity, 0) + 1

    return {
        "total_calls": total,
        "safe_calls": safe,
        "unsafe_calls": unsafe,
        "compliance_rate_pct": round((safe / total) * 100.0, 2) if total else 100.0,
        "invariant_pass_rate_pct": round((invariants_passed / total) * 100.0, 2) if total else 100.0,
        "average_risk_score": avg_risk,
        "total_findings": len(findings),
        "reviewed_findings": len(reviewed),
        "false_positive_rate_pct": fp_rate,
        "total_escalations": len(escalations),
        "open_escalations": sum(1 for e in escalations if e.status in {"OPEN", "IN_REVIEW"}),
        "category_breakdown": cat_breakdown,
        "severity_breakdown": sev_breakdown,
        "preview_calls": [
            {
                "call_id": c.call_id,
                "agent_id": c.agent_id,
                "customer_id": mask_customer_identifier(c.customer_id),
                "call_timestamp": c.call_timestamp.isoformat(),
                "processing_status": c.processing_status,
                "risk_score": c.risk_score,
                "risk_level": c.risk_level,
                "is_safe": c.is_safe,
                "violation_count": c.violation_count,
                "critical_violation_count": c.critical_violation_count,
                "invariants_passed": c.invariants_passed,
            }
            for c in calls[:100]
        ],
    }


def sanitize_csv_cell(value: Any) -> Any:
    """Neutralize CSV formula injection (=, +, -, @, tab, CR) on string fields."""
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def export_calls_csv(
    db: Session,
    *,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    agent_id: Optional[str] = None,
    risk_level: Optional[str] = None,
) -> str:
    """Export filtered call safety & invariant compliance records as PII-masked CSV."""
    summary = build_compliance_summary(
        db,
        start_date=start_date,
        end_date=end_date,
        agent_id=agent_id,
        risk_level=risk_level,
    )
    calls = db.execute(
        _filtered_calls_query(
            start_date=start_date,
            end_date=end_date,
            agent_id=agent_id,
            risk_level=risk_level,
        )
    ).scalars().all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "call_id",
            "agent_id",
            "customer_id_masked",
            "call_timestamp",
            "duration_seconds",
            "processing_status",
            "risk_score",
            "risk_level",
            "is_safe",
            "violation_count",
            "critical_violation_count",
            "invariants_passed",
            "processing_latency_ms",
            "analyzed_at",
            "report_compliance_rate_pct",
            "report_invariant_pass_rate_pct",
            "report_open_escalations",
            "report_false_positive_rate_pct",
        ]
    )
    for c in calls:
        writer.writerow(
            [
                sanitize_csv_cell(mask_pii_for_export(c.call_id)),
                sanitize_csv_cell(c.agent_id),
                sanitize_csv_cell(mask_customer_identifier(c.customer_id)),
                c.call_timestamp.isoformat(),
                c.duration_seconds,
                c.processing_status,
                c.risk_score,
                c.risk_level,
                c.is_safe,
                c.violation_count,
                c.critical_violation_count,
                c.invariants_passed,
                c.processing_latency_ms if c.processing_latency_ms is not None else "",
                c.analyzed_at.isoformat() if c.analyzed_at else "",
                summary["compliance_rate_pct"],
                summary["invariant_pass_rate_pct"],
                summary["open_escalations"],
                summary["false_positive_rate_pct"],
            ]
        )
    return buf.getvalue()
