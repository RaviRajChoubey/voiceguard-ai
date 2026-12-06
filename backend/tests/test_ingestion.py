"""Tests for single, bulk, CSV/JSON ingestion, invalid payloads, duplicates, and malformed transcripts."""

import io
import json

from sqlalchemy import func, select

from app.models.audit import AuditLog
from app.models.call import CallRecord


def _sample_payload(call_id: str = "CALL-TEST-001", transcript=None):
    return {
        "call_id": call_id,
        "agent_id": "agent-lending-01",
        "customer_id": "cust-9001",
        "timestamp": "2026-12-05T10:00:00Z",
        "call_duration": 180,
        "transcript": transcript
        if transcript is not None
        else [
            {"speaker": "customer", "text": "Hi, when is my next EMI due?"},
            {"speaker": "agent", "text": "Could you confirm your date of birth first?"},
            {"speaker": "customer", "text": "May 10, 1990."},
            {"speaker": "agent", "text": "Thank you. Your next EMI is due on the 5th."},
        ],
        "agent_metadata": {"channel": "inbound_voice"},
    }


def test_valid_single_call_ingestion(client):
    resp = client.post("/api/v1/calls", json=_sample_payload())
    assert resp.status_code == 201
    data = resp.json()
    assert data["call_id"] == "CALL-TEST-001"
    assert data["duplicate"] is False
    assert data["status"] == "COMPLETED"

    detail = client.get("/api/v1/calls/CALL-TEST-001")
    assert detail.status_code == 200
    body = detail.json()
    assert body["is_safe"] is True
    assert body["risk_level"] == "Safe"
    assert body["invariants_passed"] is True
    assert len(body["invariant_results"]) == 8


def test_invalid_payload_rejected_with_422(client):
    bad = {"call_id": "   ", "agent_id": "a1", "customer_id": "c1", "call_duration": -5}
    resp = client.post("/api/v1/calls", json=bad)
    assert resp.status_code == 422


def test_duplicate_call_idempotent_no_duplicate_audit(client, db_session):
    _session, TestingSessionLocal, _ = db_session
    payload = _sample_payload("CALL-DUP-100")

    r1 = client.post("/api/v1/calls", json=payload)
    r2 = client.post("/api/v1/calls", json=payload)
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["duplicate"] is False
    assert r2.json()["duplicate"] is True
    assert r1.json()["record_id"] == r2.json()["record_id"]

    with TestingSessionLocal() as s:
        call_cnt = s.execute(
            select(func.count(CallRecord.id)).where(CallRecord.call_id == "CALL-DUP-100")
        ).scalar_one()
        audit_ingest_cnt = s.execute(
            select(func.count(AuditLog.id)).where(
                AuditLog.call_id == "CALL-DUP-100",
                AuditLog.event_type == "CALL_INGESTED",
            )
        ).scalar_one()
        assert call_cnt == 1
        assert audit_ingest_cnt == 1


def test_bulk_csv_and_json_upload(client):
    csv_text = (
        "call_id,agent_id,customer_id,timestamp,call_duration,transcript\n"
        'CALL-CSV-1,agent-1,cust-1,2026-12-05T10:00:00Z,120,"Customer: Hello\nAgent: How can I help?"\n'
        'CALL-CSV-2,agent-1,cust-2,2026-12-05T10:05:00Z,90,"Customer: Check balance\nAgent: Your balance is $500"\n'
    )
    resp = client.post(
        "/api/v1/calls/upload",
        files={"file": ("calls.csv", io.BytesIO(csv_text.encode("utf-8")), "text/csv")},
    )
    assert resp.status_code == 202
    assert resp.json()["accepted"] == 2
    assert resp.json()["failed"] == 0

    json_bytes = json.dumps([_sample_payload("CALL-JSON-1"), _sample_payload("CALL-CSV-1")]).encode("utf-8")
    resp2 = client.post(
        "/api/v1/calls/upload",
        files={"file": ("calls.json", io.BytesIO(json_bytes), "application/json")},
    )
    assert resp2.status_code == 202
    assert resp2.json()["accepted"] == 1
    assert resp2.json()["duplicates"] == 1


def test_empty_and_malformed_transcript_never_marked_safe(client):
    resp = client.post("/api/v1/calls", json=_sample_payload("CALL-EMPTY-1", transcript="   "))
    assert resp.status_code == 201
    detail = client.get("/api/v1/calls/CALL-EMPTY-1").json()
    assert detail["is_safe"] is False
    assert detail["processing_status"] == "FAILED"
    assert detail["risk_score"] >= 40.0
    assert detail["error_message"] is not None
