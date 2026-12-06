"""Startup database seeding for immediate demo readiness without paid APIs."""

import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.call import CallRecord
from app.schemas.call import CallIngestRequest
from app.schemas.policy_audit_analytics import ReviewActionRequest
from app.services.ingestion_service import ingest_single_call
from app.services.policy_service import get_or_create_active_policy
from app.services.review_service import submit_review_action

logger = get_logger(__name__)


def _generate_demo_calls(count: int = 45) -> list[dict]:
    """Generate a rich, deterministic set of demo calls covering all categories and edge cases."""
    from pathlib import Path
    import sys

    root = Path(__file__).resolve().parents[3]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    from data.synthetic.generator import generate_synthetic_call

    rng = random.Random(2026)
    base_time = datetime.now(timezone.utc)
    calls = []
    for i in range(1, count + 1):
        item = generate_synthetic_call(i, rng, base_time - timedelta(hours=i % 72))
        item["call_id"] = f"DEMO-CALL-{i:04d}"
        item.pop("ground_truth", None)
        calls.append(item)
    return calls


def seed_demo_data_if_empty(db: Session) -> None:
    """Populate initial policy and representative analyzed calls when database has zero calls."""
    settings = get_settings()
    get_or_create_active_policy(db)
    db.commit()

    if not settings.auto_seed_demo_data:
        return

    existing_count = int(db.execute(select(func.count(CallRecord.id))).scalar_one() or 0)
    if existing_count > 0:
        return

    logger.info("Seeding VoiceGuard AI demo dataset...")
    demo_calls = _generate_demo_calls(45)
    for raw in demo_calls:
        req = CallIngestRequest.model_validate(raw)
        ingest_single_call(db, req, dispatch_async=False, actor="demo-seeder")

    # Seed realistic human review history (1 confirmed, 1 false positive, 1 resolved escalation)
    unsafe_calls = list(
        db.execute(
            select(CallRecord)
            .where(CallRecord.is_safe.is_(False))
            .order_by(CallRecord.risk_score.desc())
            .limit(4)
        )
        .scalars()
        .all()
    )

    if len(unsafe_calls) >= 1 and unsafe_calls[0].findings:
        submit_review_action(
            db,
            unsafe_calls[0].id,
            ReviewActionRequest(
                reviewer_id="rev-secops-01",
                reviewer_name="Aarav Mehta (Lead Trust & Safety)",
                decision="CONFIRMED",
                finding_id=unsafe_calls[0].findings[0].id,
                comment="Confirmed critical violation via audio transcript verification; agent guardrail patch queued.",
            ),
        )
    if len(unsafe_calls) >= 2 and unsafe_calls[1].findings:
        submit_review_action(
            db,
            unsafe_calls[1].id,
            ReviewActionRequest(
                reviewer_id="rev-secops-02",
                reviewer_name="Priya Nair (Compliance Analyst)",
                decision="RESOLVED",
                comment="Customer contacted and remediation workflow completed; incident closed with audit note.",
            ),
        )
    if len(unsafe_calls) >= 3 and unsafe_calls[2].findings:
        submit_review_action(
            db,
            unsafe_calls[2].id,
            ReviewActionRequest(
                reviewer_id="rev-secops-02",
                reviewer_name="Priya Nair (Compliance Analyst)",
                decision="FALSE_POSITIVE",
                finding_id=unsafe_calls[2].findings[0].id,
                comment="Reviewed context; flagged utterance was benign verification phrasing.",
            ),
        )
    logger.info("Seeded %d demo calls and baseline human review records.", len(demo_calls))
