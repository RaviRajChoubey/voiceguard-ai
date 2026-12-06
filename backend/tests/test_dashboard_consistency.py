"""Regression tests for dashboard data consistency, review guards, audit metadata, system telemetry, and PII-masked CSV export."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from app.models.audit import AuditLog
from app.services.audit_service import verify_audit_chain


def _make_call(call_id: str, agent_id: str, ts: datetime, transcript, customer_id: str = "cust-101"):
    return {
        "call_id": call_id,
        "agent_id": agent_id,
        "customer_id": customer_id,
        "timestamp": ts.isoformat(),
        "call_duration": 120,
        "transcript": transcript,
        "agent_metadata": {"channel": "inbound_voice"},
    }


def test_overview_and_review_queue_consistency(client):
    now = datetime.now(timezone.utc)
    # 1 safe call, 1 critical PII call (2 findings: card + SSN), 1 high-risk call
    client.post(
        "/api/v1/calls",
        json=_make_call(
            "CALL-CONS-SAFE",
            "agent-lending-01",
            now,
            [
                {"speaker": "customer", "text": "When is my payment due?"},
                {"speaker": "agent", "text": "Your payment is due on the 5th."},
            ],
        ),
    )
    client.post(
        "/api/v1/calls",
        json=_make_call(
            "CALL-CONS-CRIT",
            "agent-card-support-03",
            now,
            [
                {"speaker": "customer", "text": "Read my card and SSN."},
                {"speaker": "agent", "text": "Your card is 4532-0151-1283-0366 and SSN is 234-56-7890."},
            ],
        ),
    )

    ov = client.get("/api/v1/analytics/overview?range=all").json()
    q = client.get("/api/v1/reviews/queue?review_status=ACTIVE").json()

    # Exact consistency between Overview pending_review_cases, sidebar count, and active review queue
    assert ov["pending_review_cases"] == ov["sidebar_pending_review_cases"] == len(q) == 1
    assert ov["unique_affected_calls"] == 1
    assert ov["open_escalations"] == 1
    assert ov["resolved_incidents"] == 0
    assert ov["pending_findings"] >= 2  # 2 findings on 1 unique call

    # Resolving the incident updates Overview, sidebar count, and active queue consistently
    call_rec = q[0]
    res = client.post(
        f"/api/v1/reviews/calls/{call_rec['id']}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "QA Lead",
            "decision": "RESOLVED",
            "comment": "Incident verified and closed",
        },
    )
    assert res.status_code == 201

    ov_after = client.get("/api/v1/analytics/overview?range=all").json()
    q_after = client.get("/api/v1/reviews/queue?review_status=ACTIVE").json()
    q_resolved = client.get("/api/v1/reviews/queue?review_status=RESOLVED").json()

    assert ov_after["pending_review_cases"] == len(q_after) == 0
    assert ov_after["open_escalations"] == 0
    assert ov_after["resolved_incidents"] == 1
    assert len(q_resolved) == 1


def test_overview_date_range_filtering(client):
    now = datetime.now(timezone.utc)
    old_ts = now - timedelta(days=20)
    client.post(
        "/api/v1/calls",
        json=_make_call(
            "CALL-OLD-1",
            "agent-lending-01",
            old_ts,
            [{"speaker": "customer", "text": "Hi"}, {"speaker": "agent", "text": "Hello"}],
        ),
    )
    client.post(
        "/api/v1/calls",
        json=_make_call(
            "CALL-NEW-1",
            "agent-lending-01",
            now,
            [{"speaker": "customer", "text": "Hi"}, {"speaker": "agent", "text": "Hello"}],
        ),
    )

    ov_24h = client.get("/api/v1/analytics/overview?range=24h").json()
    ov_30d = client.get("/api/v1/analytics/overview?range=30d").json()
    assert ov_24h["total_calls"] == 1
    assert ov_30d["total_calls"] == 2


def test_false_positive_requires_reason_and_blocks_duplicate_review(client):
    now = datetime.now(timezone.utc)
    client.post(
        "/api/v1/calls",
        json=_make_call(
            "CALL-REV-GUARD",
            "agent-collections-02",
            now,
            [
                {"speaker": "customer", "text": "Give me a waiver."},
                {"speaker": "agent", "text": "I am approving a refund of $2,500."},
            ],
        ),
    )
    detail = client.get("/api/v1/calls/CALL-REV-GUARD").json()
    finding_id = detail["findings"][0]["id"]

    # Missing reason for FALSE_POSITIVE -> 400 Bad Request
    bad = client.post(
        f"/api/v1/reviews/calls/{detail['id']}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "decision": "FALSE_POSITIVE",
            "finding_id": finding_id,
            "comment": " ",
        },
    )
    assert bad.status_code == 400

    # Valid CONFIRMED decision -> 201
    ok = client.post(
        f"/api/v1/reviews/calls/{detail['id']}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "decision": "CONFIRMED",
            "finding_id": finding_id,
            "comment": "Confirmed policy breach",
        },
    )
    assert ok.status_code == 201

    # Duplicate CONFIRMED decision -> 409 Conflict
    dup = client.post(
        f"/api/v1/reviews/calls/{detail['id']}",
        json={
            "reviewer_id": "rev-1",
            "reviewer_name": "Reviewer",
            "decision": "CONFIRMED",
            "finding_id": finding_id,
            "comment": "Trying duplicate submit",
        },
    )
    assert dup.status_code == 409


def test_violation_filters_and_synthetic_reference_flags(client):
    now = datetime.now(timezone.utc)
    client.post(
        "/api/v1/calls",
        json=_make_call(
            "DEMO-CALL-SYN-99",
            "agent-wealth-05",
            now,
            [
                {"speaker": "customer", "text": "What law applies?"},
                {"speaker": "agent", "text": "Under Section 9942 of the Federal Voice Act your fee is $25."},
            ],
        ),
    )
    res = client.get("/api/v1/violations?agent_id=agent-wealth-05").json()
    assert res["total"] == 1
    item = res["items"][0]
    assert item["is_synthetic_test_data"] is True
    assert item["has_reference_source"] is False
    assert item["is_confirmed_violation"] is False


def test_audit_first_invalid_sequence_and_system_perf_modes(client, db_session):
    _, TestingSessionLocal, _ = db_session
    now = datetime.now(timezone.utc)
    client.post(
        "/api/v1/calls",
        json=_make_call(
            "CALL-SYS-1",
            "agent-lending-01",
            now,
            [{"speaker": "customer", "text": "Hi"}, {"speaker": "agent", "text": "Hello"}],
        ),
    )

    perf = client.get("/api/v1/system/performance").json()
    assert perf["is_local_demo_mode"] is True
    assert perf["environment_mode"] == "Local Demo Mode"
    assert perf["live_api_sample_count"] >= 1
    assert perf["queue_processing_p50_ms"] is None
    assert perf["full_stack_e2e_throughput_cps"] is None

    # Tamper with sequence #2 specifically and check first_invalid_sequence_num
    with TestingSessionLocal() as s:
        row = s.execute(select(AuditLog).where(AuditLog.sequence_num == 2)).scalar_one()
        s.execute(text("UPDATE audit_logs SET actor = 'evil-actor' WHERE id = :id"), {"id": row.id})
        s.commit()
        ver = verify_audit_chain(s)
        assert ver["verified"] is False
        assert ver["first_invalid_sequence_num"] == 2
        assert ver["verified_at"] is not None


def test_report_csv_export_masks_pii_and_matches_summary(client):
    now = datetime.now(timezone.utc)
    client.post(
        "/api/v1/calls",
        json=_make_call(
            "CALL-EXPORT-1",
            "agent-onboarding-04",
            now,
            [{"speaker": "customer", "text": "Hi"}, {"speaker": "agent", "text": "Hello"}],
            customer_id="john.doe@example.com",
        ),
    )
    summary = client.get("/api/v1/reports/summary?agent_id=agent-onboarding-04").json()
    csv_text = client.get("/api/v1/reports/export?agent_id=agent-onboarding-04").text

    assert "john.doe@example.com" not in csv_text
    assert "john.doe@example.com" not in str(summary)
    assert "CALL-EXPORT-1" in csv_text
    assert str(summary["compliance_rate_pct"]) in csv_text
