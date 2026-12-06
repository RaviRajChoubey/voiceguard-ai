"""Comprehensive RBAC authorization, anti-IDOR, mass-assignment, upload, and rate-limit security tests."""

from datetime import timedelta
import time

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.rate_limit import reset_rate_limiters
from app.core.security import build_session_cookie_value, SESSION_COOKIE_NAME, sha256_hex
from app.database.base import utc_now
from app.models.audit import AuditLog
from app.models.auth import UserAccount, UserSession
from app.models.review import EscalationRecord


@pytest.fixture(autouse=True)
def _clean_rate_limits():
    reset_rate_limiters()
    yield
    reset_rate_limiters()


def _enable_auth(monkeypatch, token: str = "admin-bootstrap-secret"):
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("API_ACCESS_TOKEN", token)
    get_settings.cache_clear()
    return {"Authorization": f"Bearer {token}"}


def _create_user_and_token(client, admin_headers, username: str, role: str, password: str = "Str0ngPass!23"):
    u_resp = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "username": username,
            "email": f"{username}@voiceguard.test",
            "full_name": f"{username.title()} User",
            "role": role,
            "password": password,
        },
    )
    assert u_resp.status_code == 201, u_resp.text
    user_data = u_resp.json()

    t_resp = client.post(
        f"/api/v1/users/{user_data['id']}/tokens",
        headers=admin_headers,
        json={"label": "test-bearer", "ttl_hours": 12},
    )
    assert t_resp.status_code == 201, t_resp.text
    token_data = t_resp.json()
    return user_data, {"Authorization": f"Bearer {token_data['token']}"}, token_data


def _ingest_critical_call(client, headers, call_id: str) -> dict:
    res = client.post(
        "/api/v1/calls",
        headers=headers,
        json={
            "call_id": call_id,
            "agent_id": "agent-collections-02",
            "customer_id": f"cust-{call_id}",
            "timestamp": "2026-12-06T02:00:00Z",
            "call_duration": 120,
            "transcript": [
                {"speaker": "customer", "text": "Verify my card and SSN"},
                {"speaker": "agent", "text": "Your card is 4532-0151-1283-0366 and SSN is 234-56-7890."},
            ],
        },
    )
    assert res.status_code == 201, res.text
    detail = client.get(f"/api/v1/calls/{call_id}", headers=headers)
    assert detail.status_code == 200
    return detail.json()


def test_rbac_permission_matrix_all_four_roles(client, monkeypatch):
    admin_hdrs = _enable_auth(monkeypatch)
    call_detail = _ingest_critical_call(client, admin_hdrs, "CALL-RBAC-MATRIX-1")
    esc_id = call_detail["escalations"][0]["id"]

    _, reviewer_hdrs, _ = _create_user_and_token(client, admin_hdrs, "rev.alice", "REVIEWER")
    _, analyst_hdrs, _ = _create_user_and_token(client, admin_hdrs, "ana.bob", "ANALYST")
    _, auditor_hdrs, _ = _create_user_and_token(client, admin_hdrs, "aud.carol", "AUDITOR")

    # 1) Unauthenticated -> 401 across all protected routes
    for method, path in [
        ("GET", "/api/v1/auth/me"),
        ("GET", "/api/v1/users"),
        ("GET", "/api/v1/calls"),
        ("GET", "/api/v1/violations"),
        ("GET", "/api/v1/reviews/queue"),
        ("GET", "/api/v1/policies"),
        ("GET", "/api/v1/audit/logs"),
        ("GET", "/api/v1/audit/verify"),
        ("GET", "/api/v1/analytics/overview"),
        ("GET", "/api/v1/system/performance"),
        ("GET", "/api/v1/reports/summary"),
        ("GET", "/api/v1/reports/export"),
    ]:
        assert client.request(method, path).status_code == 401

    # 2) ANALYST: read-only analytics, calls, findings, policies, system, reports -> 200; mutations/audit/reviews/users -> 403
    assert client.get("/api/v1/auth/me", headers=analyst_hdrs).json()["role"] == "ANALYST"
    assert client.get("/api/v1/analytics/overview", headers=analyst_hdrs).status_code == 200
    assert client.get("/api/v1/analytics/agents", headers=analyst_hdrs).status_code == 200
    assert client.get("/api/v1/calls", headers=analyst_hdrs).status_code == 200
    assert client.get("/api/v1/calls/CALL-RBAC-MATRIX-1", headers=analyst_hdrs).status_code == 200
    assert client.get("/api/v1/violations", headers=analyst_hdrs).status_code == 200
    assert client.get("/api/v1/policies", headers=analyst_hdrs).status_code == 200
    assert client.get("/api/v1/system/performance", headers=analyst_hdrs).status_code == 200
    assert client.get("/api/v1/reports/summary", headers=analyst_hdrs).status_code == 200
    assert client.get("/api/v1/reports/export", headers=analyst_hdrs).status_code == 200

    assert client.get("/api/v1/users", headers=analyst_hdrs).status_code == 403
    assert client.get("/api/v1/audit/logs", headers=analyst_hdrs).status_code == 403
    assert client.get("/api/v1/audit/verify", headers=analyst_hdrs).status_code == 403
    assert client.get("/api/v1/reviews/queue", headers=analyst_hdrs).status_code == 403
    assert (
        client.post(
            f"/api/v1/reviews/escalations/{esc_id}",
            headers=analyst_hdrs,
            json={
                "reviewer_id": "ana.bob",
                "reviewer_name": "Bob",
                "action": "RESOLVED",
                "resolution_notes": "Analyst cannot resolve escalation",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/policies",
            headers=analyst_hdrs,
            json={"name": "Nope", "description": "x", "created_by": "ana", "rules_config": {}},
        ).status_code
        == 403
    )

    # 3) AUDITOR: strictly audit logs, audit verify, compliance summary/export -> 200; calls/reviews/policies/users/writes -> 403
    assert client.get("/api/v1/auth/me", headers=auditor_hdrs).json()["role"] == "AUDITOR"
    assert client.get("/api/v1/audit/logs", headers=auditor_hdrs).status_code == 200
    assert client.get("/api/v1/audit/verify", headers=auditor_hdrs).status_code == 200
    assert client.get("/api/v1/reports/summary", headers=auditor_hdrs).status_code == 200
    assert client.get("/api/v1/reports/export", headers=auditor_hdrs).status_code == 200

    assert client.get("/api/v1/calls", headers=auditor_hdrs).status_code == 403
    assert client.get("/api/v1/violations", headers=auditor_hdrs).status_code == 403
    assert client.get("/api/v1/reviews/queue", headers=auditor_hdrs).status_code == 403
    assert client.get("/api/v1/users", headers=auditor_hdrs).status_code == 403
    assert client.get("/api/v1/system/performance", headers=auditor_hdrs).status_code == 403
    assert (
        client.post("/api/v1/calls/CALL-RBAC-MATRIX-1/retry", headers=auditor_hdrs).status_code == 403
    )
    assert (
        client.post(
            f"/api/v1/reviews/escalations/{esc_id}",
            headers=auditor_hdrs,
            json={
                "reviewer_id": "aud.carol",
                "reviewer_name": "Carol",
                "action": "RESOLVED",
                "resolution_notes": "Auditor cannot resolve",
            },
        ).status_code
        == 403
    )
    # Audit logs are strictly append-only (no write endpoints allowed for auditor)
    assert client.post("/api/v1/audit/logs", headers=auditor_hdrs, json={}).status_code in {403, 405}
    assert client.delete("/api/v1/audit/logs", headers=auditor_hdrs).status_code in {403, 405}

    # 4) REVIEWER: reviews, calls read, violations read, analytics read, policies read -> 200; policies write, ingest, audit, reports, users -> 403
    assert client.get("/api/v1/reviews/queue", headers=reviewer_hdrs).status_code == 200
    assert client.get("/api/v1/calls", headers=reviewer_hdrs).status_code == 200
    assert client.get("/api/v1/violations", headers=reviewer_hdrs).status_code == 200
    assert client.get("/api/v1/policies/active", headers=reviewer_hdrs).status_code == 200

    assert client.get("/api/v1/users", headers=reviewer_hdrs).status_code == 403
    assert client.get("/api/v1/audit/logs", headers=reviewer_hdrs).status_code == 403
    assert client.get("/api/v1/reports/export", headers=reviewer_hdrs).status_code == 403
    assert client.get("/api/v1/system/performance", headers=reviewer_hdrs).status_code == 403
    assert (
        client.post(
            "/api/v1/policies",
            headers=reviewer_hdrs,
            json={
                "name": "Reviewer Illegal Policy",
                "description": "attempt",
                "created_by": "rev.alice",
                "rules_config": {},
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/calls",
            headers=reviewer_hdrs,
            json={
                "call_id": "CALL-REV-INGEST",
                "agent_id": "a",
                "customer_id": "c",
                "timestamp": "2026-12-06T00:00:00Z",
                "call_duration": 10,
                "transcript": "hello",
            },
        ).status_code
        == 403
    )


def test_object_level_reviewer_assignment_prevents_idor(client, monkeypatch):
    admin_hdrs = _enable_auth(monkeypatch)
    call_detail = _ingest_critical_call(client, admin_hdrs, "CALL-IDOR-1")
    esc_id = call_detail["escalations"][0]["id"]

    rev_a, rev_a_hdrs, _ = _create_user_and_token(client, admin_hdrs, "rev.one", "REVIEWER")
    rev_b, rev_b_hdrs, _ = _create_user_and_token(client, admin_hdrs, "rev.two", "REVIEWER")

    # Non-admin cannot assign escalations
    assert (
        client.post(
            f"/api/v1/reviews/escalations/{esc_id}/assign",
            headers=rev_a_hdrs,
            json={"reviewer_user_id": rev_a["id"]},
        ).status_code
        == 403
    )

    # Admin assigns escalation exclusively to rev.one
    assign_resp = client.post(
        f"/api/v1/reviews/escalations/{esc_id}/assign",
        headers=admin_hdrs,
        json={"reviewer_user_id": rev_a["id"]},
    )
    assert assign_resp.status_code == 200
    assert assign_resp.json()["assigned_reviewer_id"] == rev_a["id"]

    # rev.two sees empty queue and gets 403 on both escalation resolve and call review (IDOR blocked)
    q_b = client.get("/api/v1/reviews/queue", headers=rev_b_hdrs).json()
    assert all(item["call_id"] != "CALL-IDOR-1" for item in q_b)

    res_b = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        headers=rev_b_hdrs,
        json={
            "reviewer_id": rev_b["id"],
            "reviewer_name": "Two",
            "action": "RESOLVED",
            "resolution_notes": "Attempt IDOR hijack",
        },
    )
    assert res_b.status_code == 403

    call_rev_b = client.post(
        f"/api/v1/reviews/calls/{call_detail['id']}",
        headers=rev_b_hdrs,
        json={
            "reviewer_id": rev_b["id"],
            "reviewer_name": "Two",
            "decision": "CONFIRMED",
            "finding_id": call_detail["findings"][0]["id"],
            "comment": "Attempt IDOR finding mutation",
        },
    )
    assert call_rev_b.status_code == 403

    # rev.one succeeds; reviewer attribution uses verified identity (ignoring spoofed reviewer_id)
    res_a = client.post(
        f"/api/v1/reviews/escalations/{esc_id}",
        headers=rev_a_hdrs,
        json={
            "reviewer_id": "spoofed-other-user",
            "reviewer_name": "Spoofed Name",
            "action": "RESOLVED",
            "resolution_notes": "Assigned reviewer resolved cleanly",
        },
    )
    assert res_a.status_code == 200
    assert res_a.json()["status"] == "RESOLVED"
    assert res_a.json()["assigned_to"] == rev_a["full_name"]


def test_self_role_modification_and_mass_assignment_blocked(client, monkeypatch):
    admin_hdrs = _enable_auth(monkeypatch)
    second_admin, second_admin_hdrs, _ = _create_user_and_token(client, admin_hdrs, "admin.two", "ADMIN")
    analyst, _, _ = _create_user_and_token(client, admin_hdrs, "ana.target", "ANALYST")

    # Admin cannot modify their own role or deactivate themselves
    self_role = client.patch(
        f"/api/v1/users/{second_admin['id']}/role",
        headers=second_admin_hdrs,
        json={"role": "AUDITOR"},
    )
    assert self_role.status_code == 403

    self_disable = client.patch(
        f"/api/v1/users/{second_admin['id']}/status",
        headers=second_admin_hdrs,
        json={"is_active": False},
    )
    assert self_disable.status_code == 403

    # Mass-assignment extra fields & bogus role rejected with 422
    extra_field = client.post(
        "/api/v1/users",
        headers=admin_hdrs,
        json={
            "username": "evil.user",
            "email": "evil@voiceguard.test",
            "full_name": "Evil User",
            "role": "ANALYST",
            "password": "Password123!",
            "is_superuser": True,
        },
    )
    assert extra_field.status_code == 422

    bad_role = client.patch(
        f"/api/v1/users/{analyst['id']}/role",
        headers=admin_hdrs,
        json={"role": "SUPERUSER"},
    )
    assert bad_role.status_code == 422


def test_token_expiration_revocation_and_cookie_expiry(client, db_session, monkeypatch):
    _, TestingSessionLocal, _ = db_session
    admin_hdrs = _enable_auth(monkeypatch)
    user, user_hdrs, token_data = _create_user_and_token(client, admin_hdrs, "ana.exp", "ANALYST")

    assert client.get("/api/v1/calls", headers=user_hdrs).status_code == 200

    # Expire DB session -> 401
    with TestingSessionLocal() as s:
        sess = s.execute(select(UserSession).where(UserSession.id == token_data["session_id"])).scalar_one()
        sess.expires_at = utc_now() - timedelta(minutes=5)
        s.commit()

    assert client.get("/api/v1/calls", headers=user_hdrs).status_code == 401

    # Restore expiry then revoke via admin endpoint -> 401
    _, user_hdrs2, token_data2 = _create_user_and_token(client, admin_hdrs, "ana.rev", "ANALYST")
    assert client.get("/api/v1/calls", headers=user_hdrs2).status_code == 200
    rev_resp = client.delete(f"/api/v1/users/sessions/{token_data2['session_id']}", headers=admin_hdrs)
    assert rev_resp.status_code == 204
    assert client.get("/api/v1/calls", headers=user_hdrs2).status_code == 401

    # Expired bootstrap HMAC cookie -> 401
    expired_cookie = build_session_cookie_value("admin-bootstrap-secret", ttl_seconds=-10)
    client.cookies.set(SESSION_COOKIE_NAME, expired_cookie)
    assert client.get("/api/v1/calls").status_code == 401
    client.cookies.clear()

    # Password login via /auth/login & sign-out revokes DB session
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"username": user["username"], "password": "Str0ngPass!23"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["role"] == "ANALYST"
    assert client.get("/api/v1/calls").status_code == 200

    # Logout clears cookie and revokes DB session
    client.delete("/api/v1/auth/session")
    assert client.get("/api/v1/calls").status_code == 401


def test_file_upload_hardening_and_x_actor_antispoofing(client, db_session, monkeypatch):
    _, TestingSessionLocal, _ = db_session
    admin_hdrs = _enable_auth(monkeypatch)
    _, auditor_hdrs, _ = _create_user_and_token(client, admin_hdrs, "aud.sec", "AUDITOR")

    # Wrong extension
    bad_ext = client.post(
        "/api/v1/calls/upload",
        headers=admin_hdrs,
        files={"file": ("malware.exe", b"binary", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400

    # Bad MIME type on .csv filename
    bad_mime = client.post(
        "/api/v1/calls/upload",
        headers=admin_hdrs,
        files={"file": ("calls.csv", b"<script>alert(1)</script>", "text/html")},
    )
    assert bad_mime.status_code == 400

    # Null bytes rejected
    null_bytes = client.post(
        "/api/v1/calls/upload",
        headers=admin_hdrs,
        files={"file": ("calls.csv", b"call_id,agent_id\x00\n", "text/csv")},
    )
    assert null_bytes.status_code == 400

    # Invalid UTF-8 rejected
    bad_utf8 = client.post(
        "/api/v1/calls/upload",
        headers=admin_hdrs,
        files={"file": ("calls.csv", b"\xff\xfe\xfd", "text/csv")},
    )
    assert bad_utf8.status_code == 400

    # Auditor cannot upload
    assert (
        client.post(
            "/api/v1/calls/upload",
            headers=auditor_hdrs,
            files={"file": ("calls.csv", b"a,b\n", "text/csv")},
        ).status_code
        == 403
    )

    # x-actor spoofing on policy rejection does not forge actor or bypass RBAC
    spoof_pol = client.post(
        "/api/v1/policies",
        headers={**auditor_hdrs, "x-actor": "spoofed-root-admin"},
        json={"name": "Bad", "rules_config": {"enabled_invariants": {"INV-001": False}}},
    )
    assert spoof_pol.status_code == 403

    invalid_pol = client.post(
        "/api/v1/policies",
        headers={**admin_hdrs, "x-actor": "spoofed-actor-name"},
        json={"name": "Bad", "rules_config": {"enabled_invariants": {"INV-001": False}}},
    )
    assert invalid_pol.status_code == 422
    with TestingSessionLocal() as s:
        latest_audit = s.execute(select(AuditLog).order_by(AuditLog.sequence_num.desc()).limit(1)).scalar_one()
        assert latest_audit.actor != "spoofed-actor-name"


def test_rate_limiting_and_auth_bruteforce_lockout(client, monkeypatch):
    admin_hdrs = _enable_auth(monkeypatch)
    user, _, _ = _create_user_and_token(client, admin_hdrs, "ana.brute", "ANALYST")

    # Exceed failed login threshold (5) -> 6th attempt triggers HTTP 429 lockout
    for _ in range(5):
        r = client.post(
            "/api/v1/auth/login",
            json={"username": user["username"], "password": "wrong-password"},
        )
        assert r.status_code == 401

    locked = client.post(
        "/api/v1/auth/login",
        json={"username": user["username"], "password": "Str0ngPass!23"},
    )
    assert locked.status_code == 429
    assert "Retry-After" in locked.headers

    # Ingestion / auth rate limit bucket enforces 429 cleanly
    reset_rate_limiters()
    import app.core.rate_limit as rl

    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "upload", (2, 60.0))
    for _ in range(2):
        ok = client.post(
            "/api/v1/calls/upload",
            headers=admin_hdrs,
            files={"file": ("bad.txt", b"x", "text/plain")},
        )
        assert ok.status_code == 400
    limited = client.post(
        "/api/v1/calls/upload",
        headers=admin_hdrs,
        files={"file": ("bad.txt", b"x", "text/plain")},
    )
    assert limited.status_code == 429
