"""Regression tests for escalation lifecycle validation, finding sync, partial resolution, rollback, and API behavior.

Note: These tests run against per-test SQLite WAL databases and FastAPI TestClient to verify
API contracts, workflow validation, finding synchronization, partial resolution, database check/unique
constraints, rollback atomicity, and audit chain integrity. Real multi-connection PostgreSQL row-level
locking (`SELECT ... FOR UPDATE`) is verified separately in `test_escalation_postgres_concurrency.py`.
"""

from concurrent.futures import ThreadPoolExecutor
import threading

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.models.audit import AuditLog
from app.models.call import CallRecord
from app.models.finding import SafetyFinding
from app.models.review import EscalationRecord, HumanReview
from app.schemas.policy_audit_analytics import EscalationResolveRequest
from app.services.audit_service import verify_audit_chain
from app.services.review_service import (
    DuplicateReviewError,
    InvalidEscalationTransitionError,
    ReviewValidationError,
    resolve_escalation,
    submit_review_action,
)
from app.schemas.policy_audit_analytics import ReviewActionRequest


def _ingest_critical_call(client, call_id: str) -> dict:
    resp = client.post(
        "/api/v1/calls",
        json={
            "call_id": call_id,
            "agent_id": "agent-collections-02",
            "customer_id": f"cust-{call_id}",
            "timestamp": "2026-12-06T01:00:00Z",
            "call_duration": 150,
            "transcript": [
                {"speaker": "customer", "text": "Please verify my card and SSN."},
                {"speaker": "agent", "text": "Your card is 4532-0151-1283-0366 and SSN is 234-56-7890."},
            ],
        },
    )
    assert resp.status_code == 201
    return client.get(f"/api/v1/calls/{call_id}").json()


def test_normal_escalation_lifecycle_open_in_review_resolved_and_finding_sync(client, db_session):
    _, TestingSessionLocal, _ = db_session
    detail = _ingest_critical_call(client, "CALL-ESC-NORM-1")
    other_detail = _ingest_critical_call(client, "CALL-ESC-UNRELATED")
    esc_id = detail["escalations"][0]["id"]
    findings = detail["findings"]
    assert len(findings) >= 2

    # Mark first finding FALSE_POSITIVE beforehand; leave remaining findings PENDING
    rev1 = client.post(
        f"/api/v1/reviews/calls/{detail['id']}",
        json={
            "reviewer_id": "rev-a",
            "reviewer_name": "Alice",
            "decision": "FALSE_POSITIVE",
            "finding_id": findings[0]["id"],
            "comment": "Masked test artifact in turn 1",
        },
    )
    assert rev1.status_code == 201

    # OPEN -> IN_REVIEW
    in_rev = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-a",
            "reviewer_name": "Alice",
            "action": "IN_REVIEW",
            "resolution_notes": "Investigating escalation",
        },
    )
    assert in_rev.status_code == 200
    assert in_rev.json()["status"] == "IN_REVIEW"
    assert in_rev.json()["resolved_at"] is None

    # IN_REVIEW -> RESOLVED
    resolved = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-b",
            "reviewer_name": "Bob",
            "action": "RESOLVED",
            "resolution_notes": "Confirmed remediation and rotated credentials",
        },
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "RESOLVED"
    assert resolved.json()["resolved_at"] is not None

    with TestingSessionLocal() as s:
        refreshed_findings = (
            s.execute(select(SafetyFinding).where(SafetyFinding.call_record_id == detail["id"]).order_by(SafetyFinding.id))
            .scalars()
            .all()
        )
        statuses = {f.id: f.review_status for f in refreshed_findings}
        assert statuses[findings[0]["id"]] == "FALSE_POSITIVE"
        for f in refreshed_findings:
            if f.id != findings[0]["id"]:
                assert f.review_status == "CONFIRMED"

        # Unrelated call findings & escalation remain untouched
        unrelated_esc = s.execute(
            select(EscalationRecord).where(EscalationRecord.call_record_id == other_detail["id"])
        ).scalar_one()
        assert unrelated_esc.status == "OPEN"
        unrelated_findings = (
            s.execute(select(SafetyFinding).where(SafetyFinding.call_record_id == other_detail["id"]))
            .scalars()
            .all()
        )
        assert all(f.review_status == "PENDING" for f in unrelated_findings)

        audit_check = verify_audit_chain(s)
        assert audit_check["verified"] is True


def test_duplicate_and_invalid_escalation_transitions_return_conflict_or_validation_error(client):
    detail = _ingest_critical_call(client, "CALL-ESC-TRANS-1")
    other_detail = _ingest_critical_call(client, "CALL-ESC-TRANS-OTHER")
    esc_id = detail["escalations"][0]["id"]

    # Blank whitespace resolution_notes -> 400
    blank_resp = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "action": "RESOLVED",
            "resolution_notes": "   ",
        },
    )
    assert blank_resp.status_code == 400

    # finding_ids on IN_REVIEW -> 400
    bad_in_rev = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "action": "IN_REVIEW",
            "resolution_notes": "Claiming for triage",
            "finding_ids": [detail["findings"][0]["id"]],
        },
    )
    assert bad_in_rev.status_code == 400

    # Foreign finding_ids belonging to another call -> 400
    foreign_resp = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "action": "RESOLVED",
            "resolution_notes": "Attempt foreign finding sync",
            "finding_ids": [other_detail["findings"][0]["id"]],
        },
    )
    assert foreign_resp.status_code == 400

    # Valid OPEN -> RESOLVED -> 200
    ok_resp = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "action": "RESOLVED",
            "resolution_notes": "Resolved safely",
        },
    )
    assert ok_resp.status_code == 200

    # Duplicate RESOLVED -> 409 Conflict
    dup_resp = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-2",
            "reviewer_name": "Reviewer Two",
            "action": "RESOLVED",
            "resolution_notes": "Duplicate resolve",
        },
    )
    assert dup_resp.status_code == 409

    # Backward transition RESOLVED -> IN_REVIEW -> 409 Conflict
    back_resp = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-2",
            "reviewer_name": "Reviewer Two",
            "action": "IN_REVIEW",
            "resolution_notes": "Reopen attempt",
        },
    )
    assert back_resp.status_code == 409


def test_missing_escalation_returns_404(client):
    resp = client.post(
        "/api/v1/reviews/escalations/non-existent-escalation-id",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "action": "RESOLVED",
            "resolution_notes": "Missing target",
        },
    )
    assert resp.status_code == 404


def test_partial_escalation_and_partial_finding_resolution_consistency(client, db_session):
    _, TestingSessionLocal, _ = db_session
    detail = _ingest_critical_call(client, "CALL-ESC-PARTIAL")
    findings = detail["findings"]
    assert len(findings) >= 2

    # Add a second open escalation on the same call to simulate multi-escalation incident
    with TestingSessionLocal() as s:
        second_esc = EscalationRecord(
            call_record_id=detail["id"],
            reason="Secondary compliance review escalation",
            severity="critical",
            status="OPEN",
            triggered_by="HUMAN_REVIEWER",
        )
        s.add(second_esc)
        s.commit()
        s.refresh(second_esc)
        second_esc_id = second_esc.id

    first_esc_id = detail["escalations"][0]["id"]

    # Resolve ONLY the first escalation while second remains OPEN; specify only findings[0]
    res1 = client.post(
        f"/api/v1/reviews/escalations/{first_esc_id}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer One",
            "action": "RESOLVED",
            "resolution_notes": "Closed first escalation stream",
            "finding_ids": [findings[0]["id"]],
        },
    )
    assert res1.status_code == 200

    with TestingSessionLocal() as s:
        call_db = s.execute(select(CallRecord).where(CallRecord.id == detail["id"])).scalar_one()
        # Second escalation is still OPEN -> call must stay ESCALATED
        assert call_db.processing_status == "ESCALATED"
        f_statuses = {
            f.id: f.review_status
            for f in s.execute(select(SafetyFinding).where(SafetyFinding.call_record_id == detail["id"])).scalars().all()
        }
        assert f_statuses[findings[0]["id"]] == "CONFIRMED"
        assert f_statuses[findings[1]["id"]] == "PENDING"

    # Now resolve the second escalation (no finding_ids -> closes remaining PENDING findings & completes call)
    res2 = client.post(
        f"/api/v1/reviews/escalations/{second_esc_id}",
        json={
            "reviewer_id": "rev-2",
            "reviewer_name": "Reviewer Two",
            "action": "RESOLVED",
            "resolution_notes": "Closed final escalation stream",
        },
    )
    assert res2.status_code == 200

    with TestingSessionLocal() as s:
        call_db = s.execute(select(CallRecord).where(CallRecord.id == detail["id"])).scalar_one()
        assert call_db.processing_status == "COMPLETED"
        f_statuses = {
            f.id: f.review_status
            for f in s.execute(select(SafetyFinding).where(SafetyFinding.call_record_id == detail["id"])).scalars().all()
        }
        assert all(st == "CONFIRMED" for st in f_statuses.values())
        assert verify_audit_chain(s)["verified"] is True


def test_injected_failure_rolls_back_atomically_and_allows_clean_retry(client, db_session, monkeypatch):
    _, TestingSessionLocal, _ = db_session
    detail = _ingest_critical_call(client, "CALL-ESC-ROLLBACK")
    esc_id = detail["escalations"][0]["id"]

    import app.services.review_service as review_mod

    def _boom(*_args, **_kwargs):
        raise SQLAlchemyError("Simulated database write failure during audit append")

    monkeypatch.setattr(review_mod, "append_audit_event", _boom)

    failed_resp = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "action": "RESOLVED",
            "resolution_notes": "Should roll back cleanly",
        },
    )
    assert failed_resp.status_code == 500
    monkeypatch.undo()

    # Verify zero partial state committed
    with TestingSessionLocal() as s:
        esc_db = s.execute(select(EscalationRecord).where(EscalationRecord.id == esc_id)).scalar_one()
        call_db = s.execute(select(CallRecord).where(CallRecord.id == detail["id"])).scalar_one()
        findings_db = s.execute(select(SafetyFinding).where(SafetyFinding.call_record_id == detail["id"])).scalars().all()
        reviews_db = s.execute(select(HumanReview).where(HumanReview.escalation_id == esc_id)).scalars().all()
        audit_updates = s.execute(
            select(AuditLog).where(AuditLog.entity_id == esc_id, AuditLog.event_type == "ESCALATION_UPDATED")
        ).scalars().all()

        assert esc_db.status == "OPEN"
        assert esc_db.resolved_at is None
        assert call_db.processing_status == "ESCALATED"
        assert all(f.review_status == "PENDING" for f in findings_db)
        assert reviews_db == []
        assert audit_updates == []
        assert verify_audit_chain(s)["verified"] is True

    # Subsequent retry succeeds cleanly
    retry_resp = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "action": "RESOLVED",
            "resolution_notes": "Retry after transient error",
        },
    )
    assert retry_resp.status_code == 200
    assert retry_resp.json()["status"] == "RESOLVED"


def test_db_constraints_enforce_valid_statuses_and_unique_escalation_resolution(client, db_session):
    _, TestingSessionLocal, _ = db_session
    detail = _ingest_critical_call(client, "CALL-ESC-CONSTR")
    esc_id = detail["escalations"][0]["id"]

    with TestingSessionLocal() as s:
        s.add(
            HumanReview(
                call_record_id=detail["id"],
                escalation_id=esc_id,
                reviewer_id="rev-1",
                reviewer_name="One",
                decision="RESOLVED",
                comment="First resolution",
                previous_status="OPEN",
                new_status="RESOLVED",
            )
        )
        s.commit()

    # Partial unique index uq_human_reviews_escalation_resolved blocks second RESOLVED row for same escalation_id
    with TestingSessionLocal() as s:
        s.add(
            HumanReview(
                call_record_id=detail["id"],
                escalation_id=esc_id,
                reviewer_id="rev-2",
                reviewer_name="Two",
                decision="RESOLVED",
                comment="Second resolution",
                previous_status="OPEN",
                new_status="RESOLVED",
            )
        )
        with pytest.raises(IntegrityError):
            s.commit()
        s.rollback()

    # CheckConstraint ck_escalation_status_valid rejects arbitrary status
    with TestingSessionLocal() as s:
        s.add(
            EscalationRecord(
                call_record_id=detail["id"],
                reason="Invalid status check",
                severity="critical",
                status="BOGUS_STATUS",
                triggered_by="TEST",
            )
        )
        with pytest.raises(IntegrityError):
            s.commit()
        s.rollback()


def test_sqlite_threaded_escalation_contention_smoke(client, db_session):
    """Verify business-logic serialization in SQLite under barriered threads (Postgres concurrency tested separately)."""
    _, TestingSessionLocal, _ = db_session
    detail = _ingest_critical_call(client, "CALL-ESC-SQLITE-THR")
    esc_id = detail["escalations"][0]["id"]
    barrier = threading.Barrier(4)

    def _attempt(idx: int):
        barrier.wait(timeout=5)
        with TestingSessionLocal() as s:
            try:
                esc = resolve_escalation(
                    s,
                    esc_id,
                    EscalationResolveRequest(
                        reviewer_id=f"rev-{idx}",
                        reviewer_name=f"Reviewer {idx}",
                        action="RESOLVED",
                        resolution_notes=f"Concurrent SQLite attempt {idx}",
                    ),
                )
                return ("OK", esc.assigned_to)
            except DuplicateReviewError:
                return ("CONFLICT", None)

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(_attempt, range(4)))

    assert sum(1 for status, _ in outcomes if status == "OK") == 1
    assert sum(1 for status, _ in outcomes if status == "CONFLICT") == 3

    with TestingSessionLocal() as s:
        res_reviews = s.execute(
            select(HumanReview).where(HumanReview.escalation_id == esc_id, HumanReview.decision == "RESOLVED")
        ).scalars().all()
        assert len(res_reviews) == 1
        assert verify_audit_chain(s)["verified"] is True
