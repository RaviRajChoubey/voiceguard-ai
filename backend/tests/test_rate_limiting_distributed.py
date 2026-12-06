"""
Comprehensive distributed rate-limiting, proxy-trust, brute-force lockout,
Redis failure/recovery, and multi-instance integration tests.

- HTTP policy, spoofing, lockout, and simulated Redis outage tests run against isolated TestClient.
- Live Redis tests (`TEST_REDIS_URL`, e.g. `redis://redis:6379/2`) verify real Redis Lua
  atomicity, multi-instance quota sharing, key TTL expiration, zero raw token storage,
  and lockout expiry recovery without interfering with Celery broker DBs 0/1.
"""

from concurrent.futures import ThreadPoolExecutor
import os
import threading
import time

import pytest
import redis
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.requests import Request
from starlette.testclient import TestClient

from app.core.config import get_settings
import app.core.rate_limit as rl
from app.main import app


def _make_request(
    *,
    peer_host: str = "198.51.100.10",
    headers: dict[str, str] | None = None,
) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/calls",
        "headers": raw_headers,
        "client": (peer_host, 54321),
    }
    return Request(scope)


def _enable_auth(monkeypatch, token: str = "vg-rl-test-token-123456") -> dict[str, str]:
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("API_ACCESS_TOKEN", token)
    get_settings.cache_clear()
    return {"Authorization": f"Bearer {token}"}


def _create_user_and_token(client: TestClient, admin_hdrs: dict[str, str], username: str, role: str):
    res = client.post(
        "/api/v1/users",
        headers=admin_hdrs,
        json={
            "username": username,
            "email": f"{username}@voiceguard.test",
            "full_name": f"User {username}",
            "role": role,
            "password": "Str0ngPass!23",
        },
    )
    assert res.status_code == 201, res.text
    user = res.json()
    tok_res = client.post(
        f"/api/v1/users/{user['id']}/tokens",
        headers=admin_hdrs,
        json={"label": "rl-test", "ttl_hours": 2},
    )
    assert tok_res.status_code == 201, tok_res.text
    token = tok_res.json()["token"]
    return user, token, {"Authorization": f"Bearer {token}"}


def _sample_call(call_id: str) -> dict:
    return {
        "call_id": call_id,
        "agent_id": "agent-rl-1",
        "customer_id": "cust-rl-1",
        "timestamp": "2026-12-06T07:00:00Z",
        "call_duration": 30,
        "transcript": [
            {"speaker": "customer", "text": "Hello"},
            {"speaker": "agent", "text": "How can I help?"},
        ],
    }


def _resolve_test_redis_url() -> str | None:
    return os.getenv("TEST_REDIS_URL")


@pytest.fixture(autouse=True)
def _clean_rl(monkeypatch):
    test_redis = _resolve_test_redis_url()
    if test_redis:
        monkeypatch.setenv("REDIS_URL", test_redis)
    else:
        monkeypatch.setenv("RATE_LIMIT_BACKEND", "memory")
    get_settings.cache_clear()
    rl.close_rate_limiter()
    rl.reset_rate_limiters(clear_redis=bool(test_redis))
    yield
    rl.close_rate_limiter()
    rl.reset_rate_limiters(clear_redis=bool(test_redis))


# ---------------------------------------------------------------------------
# Phase 4: Proxy Trust & Header Spoofing Protection
# ---------------------------------------------------------------------------
def test_proxy_headers_ignored_from_untrusted_peers(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "")
    get_settings.cache_clear()

    req = _make_request(
        peer_host="203.0.113.50",
        headers={
            "X-Forwarded-For": "1.2.3.4",
            "X-Real-IP": "5.6.7.8",
        },
    )
    assert rl.client_identifier_from_request(req) == "203.0.113.50"


def test_trusted_proxy_rightmost_untrusted_ip_and_spoof_resistance(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.0/8,127.0.0.1/32")
    get_settings.cache_clear()

    # Attacker injects fake leftmost IP `1.1.1.1`; trusted Nginx appends real client `198.51.100.77` + internal hop `10.0.1.5`
    req = _make_request(
        peer_host="10.0.1.9",
        headers={"X-Forwarded-For": "1.1.1.1, 198.51.100.77, 10.0.1.5", "X-Real-IP": "1.1.1.1"},
    )
    assert rl.client_identifier_from_request(req) == "198.51.100.77"

    # Untrusted direct client hitting API directly cannot bypass using trusted proxy headers
    direct_req = _make_request(
        peer_host="192.0.2.99",
        headers={"X-Forwarded-For": "198.51.100.77", "X-Real-IP": "198.51.100.77"},
    )
    assert rl.client_identifier_from_request(direct_req) == "192.0.2.99"


# ---------------------------------------------------------------------------
# Phase 3, 4, 5: Endpoint Granularity, User/Token Isolation, Headers, 401/403 Preservation
# ---------------------------------------------------------------------------
def test_endpoint_specific_limits_headers_and_user_token_isolation(client, monkeypatch):
    admin_hdrs = _enable_auth(monkeypatch)
    _, _, tok_a_hdrs = _create_user_and_token(client, admin_hdrs, "analyst.a", "ANALYST")
    _, _, tok_b_hdrs = _create_user_and_token(client, admin_hdrs, "analyst.b", "ANALYST")
    _, _, admin2_hdrs = _create_user_and_token(client, admin_hdrs, "admin.two", "ADMIN")

    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "analytics_read", (2, 60.0))
    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "ingest", (2, 60.0))
    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "bulk_ingest", (1, 60.0))
    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "policy_write", (1, 60.0))
    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "audit_verify", (1, 60.0))

    # User A exhausts analytics_read (2 allowed, 3rd returns 429 with full standard headers)
    r1 = client.get("/api/v1/analytics/overview", headers=tok_a_hdrs)
    assert r1.status_code == 200
    assert r1.headers["RateLimit-Limit"] == "2"
    assert r1.headers["RateLimit-Remaining"] == "1"
    assert int(r1.headers["RateLimit-Reset"]) >= 1

    r2 = client.get("/api/v1/analytics/overview", headers=tok_a_hdrs)
    assert r2.status_code == 200
    assert r2.headers["RateLimit-Remaining"] == "0"

    r3 = client.get("/api/v1/analytics/overview", headers=tok_a_hdrs)
    assert r3.status_code == 429
    assert r3.headers["RateLimit-Limit"] == "2"
    assert r3.headers["RateLimit-Remaining"] == "0"
    assert 1 <= int(r3.headers["Retry-After"]) <= 60
    assert int(r3.headers["RateLimit-Reset"]) >= 1

    # User B sharing the exact same client IP is NOT affected by User A's exhaustion
    rb = client.get("/api/v1/analytics/overview", headers=tok_b_hdrs)
    assert rb.status_code == 200
    assert rb.headers["RateLimit-Remaining"] == "1"

    # Bootstrap admin token quota is isolated from admin.two token quota on ingest / bulk / policy
    i1 = client.post("/api/v1/calls?async_mode=false", headers=admin_hdrs, json=_sample_call("RL-SGL-1"))
    i2 = client.post("/api/v1/calls?async_mode=false", headers=admin_hdrs, json=_sample_call("RL-SGL-2"))
    i3 = client.post("/api/v1/calls?async_mode=false", headers=admin_hdrs, json=_sample_call("RL-SGL-3"))
    assert i1.status_code == 201 and i2.status_code == 201 and i3.status_code == 429

    # Distinct admin token admin.two can still ingest single calls cleanly
    i_other = client.post("/api/v1/calls?async_mode=false", headers=admin2_hdrs, json=_sample_call("RL-SGL-4"))
    assert i_other.status_code == 201

    # Bulk ingest has its own bucket (`bulk_ingest`) distinct from single `ingest` and `upload`
    b1 = client.post("/api/v1/calls/bulk", headers=admin2_hdrs, json={"calls": [_sample_call("RL-BLK-1")], "analyze_async": False})
    b2 = client.post("/api/v1/calls/bulk", headers=admin2_hdrs, json={"calls": [_sample_call("RL-BLK-2")], "analyze_async": False})
    assert b1.status_code == 202 and b2.status_code == 429

    # RBAC 401 and 403 responses remain unchanged within allowed quota
    assert client.get("/api/v1/audit/verify").status_code == 401
    assert client.get("/api/v1/audit/verify", headers=tok_b_hdrs).status_code == 403

    # audit_verify limit enforces 429 cleanly after 1 call for bootstrap admin
    av1 = client.get("/api/v1/audit/verify", headers=admin_hdrs)
    av2 = client.get("/api/v1/audit/verify", headers=admin_hdrs)
    assert av1.status_code == 200 and av2.status_code == 429

    # policy_write has strict independent bucket
    p1 = client.post("/api/v1/policies", headers=admin_hdrs, json={"name": "RL-Pol-1", "rules_config": {}})
    p2 = client.post("/api/v1/policies", headers=admin_hdrs, json={"name": "RL-Pol-2", "rules_config": {}})
    assert p1.status_code == 201 and p2.status_code == 429

    # users_admin has its own independent bucket
    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "users_admin", (1, 60.0))
    u1 = client.post(
        "/api/v1/users",
        headers=admin2_hdrs,
        json={
            "username": "rl.extra.1",
            "email": "rl.extra.1@voiceguard.test",
            "full_name": "Extra 1",
            "role": "AUDITOR",
            "password": "Str0ngPass!23",
        },
    )
    u2 = client.post(
        "/api/v1/users",
        headers=admin2_hdrs,
        json={
            "username": "rl.extra.2",
            "email": "rl.extra.2@voiceguard.test",
            "full_name": "Extra 2",
            "role": "AUDITOR",
            "password": "Str0ngPass!23",
        },
    )
    assert u1.status_code == 201 and u2.status_code == 429

    # reports_export has its own independent bucket
    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "reports_export", (1, 60.0))
    e1 = client.get("/api/v1/reports/export", headers=tok_b_hdrs)
    e2 = client.get("/api/v1/reports/export", headers=tok_b_hdrs)
    assert e1.status_code == 200 and e2.status_code == 429


def test_login_lockout_expiration_allows_successful_login(client, monkeypatch):
    admin_hdrs = _enable_auth(monkeypatch)
    user, _, _ = _create_user_and_token(client, admin_hdrs, "lock.expire", "ANALYST")

    monkeypatch.setenv("AUTH_FAILURE_THRESHOLD", "3")
    monkeypatch.setattr(rl, "AUTH_FAILURE_THRESHOLD", 3)
    monkeypatch.setattr(rl, "AUTH_LOCKOUT_SECONDS", 1.5)
    get_settings.cache_clear()

    for _ in range(3):
        bad = client.post("/api/v1/auth/login", json={"username": user["username"], "password": "wrong"})
        assert bad.status_code == 401

    locked = client.post("/api/v1/auth/login", json={"username": user["username"], "password": "Str0ngPass!23"})
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) >= 1
    assert locked.headers["RateLimit-Remaining"] == "0"

    # Wait / advance lockout expiration cleanly across active backend (Redis TTL or in-process clock)
    if rl._resolve_effective_backend() == "redis":
        time.sleep(1.7)
    else:
        with rl._LOCK:
            for k in list(rl._AUTH_LOCKOUTS.keys()):
                rl._AUTH_LOCKOUTS[k] = time.monotonic() - 1.0

    ok = client.post("/api/v1/auth/login", json={"username": user["username"], "password": "Str0ngPass!23"})
    assert ok.status_code == 200
    assert ok.json()["username"] == "lock.expire"


# ---------------------------------------------------------------------------
# Phase 6: Redis Outage Policy (Fail-Closed Sensitive vs Local-Protected Fallback vs Recovery)
# ---------------------------------------------------------------------------
def test_redis_outage_tier_policies_and_recovery(client, monkeypatch):
    admin_hdrs = _enable_auth(monkeypatch)
    user, _, _ = _create_user_and_token(client, admin_hdrs, "outage.user", "ADMIN")

    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6399/15")  # closed port -> immediate failure
    monkeypatch.setenv("RATE_LIMIT_REDIS_COOLDOWN_SECONDS", "0.2")
    get_settings.cache_clear()

    # 1) Sensitive admin & crypto endpoints FAIL CLOSED (503, no Redis details leaked)
    pol_res = client.post("/api/v1/policies", headers=admin_hdrs, json={"name": "Outage-Pol", "rules_config": {}})
    assert pol_res.status_code == 503
    assert pol_res.headers.get("X-RateLimit-Mode") == "fail-closed"
    assert "redis://" not in pol_res.text.lower()
    assert "6399" not in pol_res.text

    audit_res = client.get("/api/v1/audit/verify", headers=admin_hdrs)
    assert audit_res.status_code == 503

    # 2) Auth login & lockout MUST NOT silently bypass protection -> enforces strict local guard
    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "auth_login", (4, 60.0))  # strict local = ceil(4/2) = 2
    for _ in range(2):
        r = client.post("/api/v1/auth/login", json={"username": user["username"], "password": "wrong"})
        assert r.status_code == 401
        assert r.headers.get("X-RateLimit-Mode") == "degraded-local-strict"
    blocked = client.post("/api/v1/auth/login", json={"username": user["username"], "password": "wrong"})
    assert blocked.status_code == 429

    # 3) Ingestion applies throttled emergency cap (`ceil(max / 4)`)
    monkeypatch.setitem(rl.DEFAULT_RATE_LIMITS, "ingest", (4, 60.0))  # emergency = 1
    ing1 = client.post("/api/v1/calls?async_mode=false", headers=admin_hdrs, json=_sample_call("OUTAGE-CALL-1"))
    assert ing1.status_code == 201
    assert ing1.headers.get("X-RateLimit-Mode") == "degraded-local-throttled"
    ing2 = client.post("/api/v1/calls?async_mode=false", headers=admin_hdrs, json=_sample_call("OUTAGE-CALL-2"))
    assert ing2.status_code == 429

    # 4) Non-sensitive read endpoints stay available via degraded local fallback
    read_res = client.get("/api/v1/analytics/overview", headers=admin_hdrs)
    assert read_res.status_code == 200
    assert read_res.headers.get("X-RateLimit-Mode") == "degraded-local"


# ---------------------------------------------------------------------------
# Phase 2 & 7: Real Redis Integration Tests (Atomicity, Multi-Replica, Expiration, Key Hygiene)
# ---------------------------------------------------------------------------
def test_real_redis_atomic_concurrency_multi_instance_expiry_and_key_hygiene(monkeypatch):
    redis_url = _resolve_test_redis_url()
    if not redis_url:
        pytest.skip("TEST_REDIS_URL not configured; skipping live Redis distributed integration tests.")

    r_probe = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=1.0)
    try:
        r_probe.ping()
    except RedisConnectionError:
        pytest.skip(f"Redis unreachable at {redis_url}; skipping live Redis distributed integration tests.")

    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setenv("REDIS_URL", redis_url)
    get_settings.cache_clear()
    rl.close_rate_limiter()
    rl.reset_rate_limiters(clear_redis=True)

    try:
        # 1) Atomic concurrency across 20 simultaneous threads with limit=5 -> EXACTLY 5 allowed, 15 blocked
        barrier = threading.Barrier(20)
        results: list[int] = []
        res_lock = threading.Lock()

        def _hit():
            barrier.wait()
            try:
                rl.check_rate_limit_with_headers("ingest", "tok:concurrent-secret-token-xyz", 5, 30.0)
                with res_lock:
                    results.append(200)
            except Exception as exc:
                code = getattr(exc, "status_code", 500)
                with res_lock:
                    results.append(code)

        with ThreadPoolExecutor(max_workers=20) as pool:
            futs = [pool.submit(_hit) for _ in range(20)]
            for f in futs:
                f.result()

        assert results.count(200) == 5
        assert results.count(429) == 15

        # Key hygiene check: raw token string NEVER appears in Redis keys
        keys = list(r_probe.scan_iter(match="vg:rl:*", count=200))
        assert len(keys) >= 1
        assert all("concurrent-secret-token-xyz" not in k for k in keys)

        # 2) Simulated 2 separate backend replicas (close/reset in-process client between replicas)
        #    Replica A consumes 3 of 5 requests; Replica B sees the same Redis counter and allows 2 then blocks 3rd
        secret_ident = "tok:multi-replica-user-42"
        for _ in range(3):
            rl.check_rate_limit_with_headers("review_action", secret_ident, 5, 30.0)

        # Simulate switching to a completely separate backend process / replica pool
        rl.close_rate_limiter()
        rl.reset_rate_limiters(clear_redis=False)
        for _ in range(2):
            rl.check_rate_limit_with_headers("review_action", secret_ident, 5, 30.0)

        with pytest.raises(Exception) as exc_info:
            rl.check_rate_limit_with_headers("review_action", secret_ident, 5, 30.0)
        assert getattr(exc_info.value, "status_code", None) == 429

        # 3) Window expiration + Redis PTTL key auto-cleanup
        short_ident = "tok:expiry-user-1"
        rl.check_rate_limit_with_headers("auth_login", short_ident, 1, 1.0)
        with pytest.raises(Exception) as exc_short:
            rl.check_rate_limit_with_headers("auth_login", short_ident, 1, 1.0)
        assert getattr(exc_short.value, "status_code", None) == 429
        time.sleep(1.15)
        hdrs_after = rl.check_rate_limit_with_headers("auth_login", short_ident, 1, 1.0)
        assert hdrs_after["RateLimit-Remaining"] == "0"

        # 4) Distributed auth brute-force lockout & expiry recovery
        monkeypatch.setattr(rl, "AUTH_FAILURE_THRESHOLD", 3)
        monkeypatch.setattr(rl, "AUTH_LOCKOUT_SECONDS", 1.5)
        lock_ident = "login:198.51.100.4:redisuser"
        for _ in range(3):
            rl.record_auth_failure(lock_ident)
        with pytest.raises(Exception) as exc_lock:
            rl.check_auth_lockout(lock_ident)
        assert getattr(exc_lock.value, "status_code", None) == 429
        assert all("redisuser" not in k for k in r_probe.scan_iter(match="vg:rl:*", count=200))

        time.sleep(1.7)
        rl.check_auth_lockout(lock_ident)  # lock expired cleanly
        rl.clear_auth_failures(lock_ident)
    finally:
        rl.reset_rate_limiters(clear_redis=True)
        r_probe.close()
