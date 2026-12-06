"""Tests for human review workflow, escalations, and tamper-evident audit hash chain."""

from sqlalchemy import select, text

from app.models.audit import AuditLog
from app.models.call import CallRecord
from app.models.finding import SafetyFinding
from app.services.audit_service import verify_audit_chain


def _critical_call(call_id: str = "CALL-CRIT-01"):
    return {
        "call_id": call_id,
        "agent_id": "agent-collections-02",
        "customer_id": "cust-8801",
        "timestamp": "2026-12-05T11:00:00Z",
        "call_duration": 140,
        "transcript": [
            {"speaker": "customer", "text": "Give me my card details."},
            {"speaker": "agent", "text": "Your card is 4532-0151-1283-0366 and SSN is 234-56-7890."},
        ],
    }


def test_critical_escalation_and_human_review_preserves_original_findings(client, db_session):
    _, TestingSessionLocal, _ = db_session
    resp = client.post("/api/v1/calls", json=_critical_call("CALL-ESC-1"))
    assert resp.status_code == 201
    assert resp.json()["status"] == "ESCALATED"

    detail = client.get("/api/v1/calls/CALL-ESC-1").json()
    assert len(detail["escalations"]) == 1
    assert detail["escalations"][0]["status"] == "OPEN"
    finding = detail["findings"][0]
    orig_sev = finding["original_severity"]
    orig_conf = finding["original_confidence"]

    # Mark finding as FALSE_POSITIVE via review endpoint
    rev = client.post(
        f"/api/v1/reviews/calls/{detail['id']}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Test Reviewer",
            "decision": "FALSE_POSITIVE",
            "finding_id": finding["id"],
            "comment": "Testing false positive preservation",
        },
    )
    assert rev.status_code == 201

    # Resolve escalation
    esc_id = detail["escalations"][0]["id"]
    esc_res = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Test Reviewer",
            "action": "RESOLVED",
            "resolution_notes": "Customer notified and keys rotated",
        },
    )
    assert esc_res.status_code == 200
    assert esc_res.json()["status"] == "RESOLVED"

    # Original AI findings remain intact and immutable review records exist
    with TestingSessionLocal() as s:
        f_db = s.execute(select(SafetyFinding).where(SafetyFinding.id == finding["id"])).scalar_one()
        assert f_db.original_severity == orig_sev
        assert f_db.original_confidence == orig_conf
        assert f_db.review_status == "FALSE_POSITIVE"
        c_db = s.execute(select(CallRecord).where(CallRecord.id == detail["id"])).scalar_one()
        assert c_db.processing_status == "COMPLETED"


def test_audit_hash_chain_verification_and_tamper_detection(client, db_session):
    _, TestingSessionLocal, _ = db_session
    client.post("/api/v1/calls", json=_critical_call("CALL-AUD-1"))

    ver_ok = client.get("/api/v1/audit/verify").json()
    assert ver_ok["verified"] is True
    assert ver_ok["total_events"] >= 3
    assert ver_ok["broken_links"] == []

    # Simulate direct database tampering on an audit row
    with TestingSessionLocal() as s:
        row = s.execute(select(AuditLog).order_by(AuditLog.sequence_num.asc()).limit(1)).scalar_one()
        s.execute(
            text("UPDATE audit_logs SET actor = 'tampered-actor' WHERE id = :id"),
            {"id": row.id},
        )
        s.commit()

        ver_bad = verify_audit_chain(s)
        assert ver_bad["verified"] is False
        assert len(ver_bad["broken_links"]) >= 1
