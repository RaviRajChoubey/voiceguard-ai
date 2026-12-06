"""PostgreSQL-backed concurrency integration tests for row-level locking (`SELECT ... FOR UPDATE`).

These tests intentionally do NOT use SQLite or Python global locks to simulate concurrency.
They require a live PostgreSQL instance (set `TEST_POSTGRES_URL`, e.g., from Docker PostgreSQL)
and execute independent database engines/sessions synchronized with `threading.Barrier` to prove
real PostgreSQL transaction and row-lock serialization.
"""

from concurrent.futures import ThreadPoolExecutor
import os
import threading
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.database.migrations import run_migrations
from app.database.session import build_engine
from app.models.audit import AuditLog
from app.models.call import CallRecord
from app.models.finding import SafetyFinding
from app.models.review import EscalationRecord, HumanReview
from app.schemas.call import CallIngestRequest
from app.schemas.policy_audit_analytics import EscalationResolveRequest, ReviewActionRequest
from app.services.audit_service import verify_audit_chain
from app.services.ingestion_service import ingest_single_call
from app.services.review_service import DuplicateReviewError, resolve_escalation, submit_review_action


def _resolve_postgres_test_url() -> str | None:
    return os.getenv("TEST_POSTGRES_URL") or os.getenv("VOICEGUARD_POSTGRES_TEST_URL")


@pytest.fixture()
def pg_session_factory():
    pg_url = _resolve_postgres_test_url()
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not configured; PostgreSQL concurrency tests NOT VERIFIED in this run.")

    engine = build_engine(pg_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"PostgreSQL unreachable ({type(exc).__name__}); PostgreSQL concurrency tests NOT VERIFIED.")

    run_migrations(engine=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)
    created_call_ids: list[str] = []

    try:
        yield SessionFactory, created_call_ids
    finally:
        # Clean up test call rows (cascades findings, escalations, reviews); preserve shared audit log history if non-empty
        with SessionFactory() as s:
            for cid in created_call_ids:
                row = s.execute(select(CallRecord).where(CallRecord.call_id == cid)).scalar_one_or_none()
                if row is not None:
                    s.delete(row)
            s.commit()
        engine.dispose()


def _create_pg_critical_call(SessionFactory, created_call_ids: list[str], prefix: str) -> CallRecord:
    cid = f"{prefix}-{uuid.uuid4().hex[:10]}"
    created_call_ids.append(cid)
    with SessionFactory() as s:
        res = ingest_single_call(
            s,
            CallIngestRequest(
                call_id=cid,
                agent_id="agent-pg-conc",
                customer_id=f"cust-{cid}",
                timestamp="2026-12-06T01:00:00Z",
                call_duration=120,
                transcript=[
                    {"speaker": "customer", "text": "Read my card and SSN."},
                    {"speaker": "agent", "text": "Card 4532-0151-1283-0366 and SSN 234-56-7890."},
                ],
            ),
            dispatch_async=False,
        )
        return s.execute(select(CallRecord).where(CallRecord.id == res.record_id)).scalar_one()


def test_pg_concurrent_same_escalation_two_and_six_reviewers(pg_session_factory):
    SessionFactory, created_ids = pg_session_factory

    # 1) Exactly two concurrent reviewers resolving the same escalation
    call2 = _create_pg_critical_call(SessionFactory, created_ids, "PG-TWO")
    with SessionFactory() as s:
        esc2 = s.execute(select(EscalationRecord).where(EscalationRecord.call_record_id == call2.id)).scalar_one()

    barrier2 = threading.Barrier(2)

    def _resolve_two(idx: int):
        barrier2.wait(timeout=10)
        with SessionFactory() as s:
            try:
                res = resolve_escalation(
                    s,
                    esc2.id,
                    EscalationResolveRequest(
                        reviewer_id=f"pg-rev-{idx}",
                        reviewer_name=f"PG Reviewer {idx}",
                        action="RESOLVED",
                        resolution_notes=f"Concurrent resolution {idx}",
                    ),
                )
                return ("OK", res.assigned_to)
            except DuplicateReviewError:
                return ("CONFLICT", None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes2 = list(pool.map(_resolve_two, range(2)))

    assert sum(1 for st, _ in outcomes2 if st == "OK") == 1
    assert sum(1 for st, _ in outcomes2 if st == "CONFLICT") == 1

    # 2) Six concurrent requests hitting the same escalation simultaneously
    call6 = _create_pg_critical_call(SessionFactory, created_ids, "PG-SIX")
    with SessionFactory() as s:
        esc6 = s.execute(select(EscalationRecord).where(EscalationRecord.call_record_id == call6.id)).scalar_one()

    barrier6 = threading.Barrier(6)

    def _resolve_six(idx: int):
        barrier6.wait(timeout=10)
        with SessionFactory() as s:
            try:
                res = resolve_escalation(
                    s,
                    esc6.id,
                    EscalationResolveRequest(
                        reviewer_id=f"pg-six-{idx}",
                        reviewer_name=f"PG Six {idx}",
                        action="RESOLVED",
                        resolution_notes=f"Storm {idx}",
                    ),
                )
                return ("OK", res.assigned_to)
            except DuplicateReviewError:
                return ("CONFLICT", None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes6 = list(pool.map(_resolve_six, range(6)))

    assert sum(1 for st, _ in outcomes6 if st == "OK") == 1
    assert sum(1 for st, _ in outcomes6 if st == "CONFLICT") == 5

    with SessionFactory() as s:
        assert (
            len(
                s.execute(
                    select(HumanReview).where(HumanReview.escalation_id == esc6.id, HumanReview.decision == "RESOLVED")
                )
                .scalars()
                .all()
            )
            == 1
        )
        assert (
            len(
                s.execute(
                    select(AuditLog).where(
                        AuditLog.entity_id == esc6.id, AuditLog.event_type == "ESCALATION_UPDATED"
                    )
                )
                .scalars()
                .all()
            )
            == 1
        )
        assert verify_audit_chain(s)["verified"] is True


def test_pg_concurrent_different_escalations_both_succeed_without_deadlock(pg_session_factory):
    SessionFactory, created_ids = pg_session_factory
    calls = [_create_pg_critical_call(SessionFactory, created_ids, f"PG-DIFF-{i}") for i in range(4)]
    esc_ids = []
    with SessionFactory() as s:
        for c in calls:
            esc_ids.append(
                s.execute(select(EscalationRecord.id).where(EscalationRecord.call_record_id == c.id)).scalar_one()
            )

    barrier = threading.Barrier(len(esc_ids))

    def _resolve_distinct(pair):
        idx, eid = pair
        barrier.wait(timeout=10)
        with SessionFactory() as s:
            res = resolve_escalation(
                s,
                eid,
                EscalationResolveRequest(
                    reviewer_id=f"pg-dist-{idx}",
                    reviewer_name=f"Distinct Reviewer {idx}",
                    action="RESOLVED",
                    resolution_notes=f"Resolved distinct escalation {idx}",
                ),
            )
            return res.status

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(_resolve_distinct, enumerate(esc_ids)))

    assert statuses == ["RESOLVED", "RESOLVED", "RESOLVED", "RESOLVED"]
    with SessionFactory() as s:
        assert verify_audit_chain(s)["verified"] is True


def test_pg_concurrent_escalation_resolve_vs_finding_review_no_deadlock(pg_session_factory):
    SessionFactory, created_ids = pg_session_factory
    call = _create_pg_critical_call(SessionFactory, created_ids, "PG-FINDING-RACE")
    with SessionFactory() as s:
        esc = s.execute(select(EscalationRecord).where(EscalationRecord.call_record_id == call.id)).scalar_one()
        findings = s.execute(select(SafetyFinding).where(SafetyFinding.call_record_id == call.id)).scalars().all()
        assert len(findings) >= 1
        target_finding_id = findings[0].id

    barrier = threading.Barrier(2)

    def _task_resolve():
        barrier.wait(timeout=10)
        with SessionFactory() as s:
            resolve_escalation(
                s,
                esc.id,
                EscalationResolveRequest(
                    reviewer_id="pg-race-esc",
                    reviewer_name="Esc Reviewer",
                    action="RESOLVED",
                    resolution_notes="Resolved while finding updated concurrently",
                ),
            )
            return "ESC_OK"

    def _task_review_finding():
        barrier.wait(timeout=10)
        with SessionFactory() as s:
            try:
                submit_review_action(
                    s,
                    call.id,
                    ReviewActionRequest(
                        reviewer_id="pg-race-find",
                        reviewer_name="Finding Reviewer",
                        decision="FALSE_POSITIVE",
                        finding_id=target_finding_id,
                        comment="Marked false positive concurrently",
                    ),
                )
                return "FINDING_FP"
            except DuplicateReviewError:
                return "FINDING_DUP"

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_esc = pool.submit(_task_resolve)
        fut_find = pool.submit(_task_review_finding)
        r_esc = fut_esc.result(timeout=15)
        r_find = fut_find.result(timeout=15)

    assert r_esc == "ESC_OK"
    assert r_find in {"FINDING_FP", "FINDING_DUP"}

    with SessionFactory() as s:
        esc_db = s.execute(select(EscalationRecord).where(EscalationRecord.id == esc.id)).scalar_one()
        finding_db = s.execute(select(SafetyFinding).where(SafetyFinding.id == target_finding_id)).scalar_one()
        call_db = s.execute(select(CallRecord).where(CallRecord.id == call.id)).scalar_one()
        assert esc_db.status == "RESOLVED"
        assert call_db.processing_status == "COMPLETED"
        # Canonical lock order ensures valid non-PENDING terminal review state
        if r_find == "FINDING_FP":
            assert finding_db.review_status == "FALSE_POSITIVE"
        else:
            assert finding_db.review_status == "CONFIRMED"
        assert verify_audit_chain(s)["verified"] is True


def test_pg_rollback_on_failure_preserves_consistency(pg_session_factory, monkeypatch):
    SessionFactory, created_ids = pg_session_factory
    call = _create_pg_critical_call(SessionFactory, created_ids, "PG-ROLLBACK")
    with SessionFactory() as s:
        esc = s.execute(select(EscalationRecord).where(EscalationRecord.call_record_id == call.id)).scalar_one()

    import app.services.review_service as review_mod

    monkeypatch.setattr(
        review_mod,
        "append_audit_event",
        lambda *_a, **_kw: (_ for _ in ()).throw(SQLAlchemyError("Simulated PG failure")),
    )
    with SessionFactory() as s:
        with pytest.raises(SQLAlchemyError):
            resolve_escalation(
                s,
                esc.id,
                EscalationResolveRequest(
                    reviewer_id="pg-rb",
                    reviewer_name="PG Rollback",
                    action="RESOLVED",
                    resolution_notes="Should roll back completely",
                ),
            )
    monkeypatch.undo()

    with SessionFactory() as s:
        esc_db = s.execute(select(EscalationRecord).where(EscalationRecord.id == esc.id)).scalar_one()
        assert esc_db.status == "OPEN"
        assert esc_db.resolved_at is None
        assert verify_audit_chain(s)["verified"] is True
