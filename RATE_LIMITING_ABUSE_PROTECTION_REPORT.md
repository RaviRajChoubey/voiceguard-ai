# VoiceGuard AI — Distributed Rate Limiting & Abuse Protection Report

**Audit & Verification Date (UTC):** 2026-12-06  
**Primary Implementation:** [`backend/app/core/rate_limit.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/core/rate_limit.py), [`backend/app/core/config.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/core/config.py), [`backend/app/main.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/main.py)

---

## 1. Existing Implementation Audit

Inspection prior to hardening identified six critical gaps in the legacy [`rate_limit.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/core/rate_limit.py):
1. **Process-Local Storage Only:** Sliding-window deques (`_REQUEST_BUCKETS`), auth failures (`_AUTH_FAILURES`), and lockouts (`_AUTH_LOCKOUTS`) were stored exclusively in Python memory guarded by `threading.Lock()`. Despite `redis==8.2.0` and `REDIS_URL` being deployed, counters were **not** shared across backend replicas.
2. **Header Spoofing Vulnerability:** `client_identifier_from_request()` unconditionally trusted `X-Real-IP` without checking trusted proxy CIDRs, enabling any direct client to forge arbitrary `X-Real-IP` headers and bypass auth limits and brute-force lockouts.
3. **IP-Only Quota Conflation:** Every rate-limited endpoint keyed exclusively by client IP, allowing one user behind shared NAT to exhaust quotas for other users on the same network while omitting per-credential limits.
4. **Uniform Bucket Coarseness & Unprotected Read-Heavy Routes:** Bulk JSON and file upload shared one bucket (`upload`); review/users/policies/export shared one bucket (`sensitive`); and read-heavy endpoints (`analytics`, `reports/summary`, `calls`, `violations`, `audit/logs`, `audit/verify`) had zero rate limiting (`GET /audit/verify` performs a ~4.4s cryptographic hash walk over `141K+` rows).
5. **Incomplete Rate-Limit Headers:** Only HTTP `429` returned `Retry-After`; `RateLimit-Limit`, `RateLimit-Remaining`, and `RateLimit-Reset` were absent on both normal and `429` responses.
6. **`x-actor` Anti-Spoofing (Verified Already Safe):** API ingestion and policy audit logs derive actors strictly from authenticated `Principal.username`, ignoring client `x-actor` headers.

---

## 2. Architecture & Redis-Backed Design

Extended [`rate_limit.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/core/rate_limit.py) in place (zero competing rate limiters):
- **Atomic Redis Lua Sliding Window (`_LUA_SLIDING_WINDOW_SCRIPT`):** Uses Redis server `TIME` (`now_ms`) to avoid clock skew across containers, executes `ZREMRANGEBYSCORE` + `ZCARD` + `ZADD` + `PEXPIRE` atomically in a single Redis call, and tags each ZSET member with a per-process random nonce (`_PROCESS_NONCE`) plus monotonic sequence so even multiple Docker containers sharing PID `1` never collide within the same millisecond.
- **Bounded Memory & Auto-Cleanup:** Every sliding-window and failure ZSET key carries `PEXPIRE` (`window_ms + 5000`); auth lockout keys (`vg:rl:auth_lock:*`) expire automatically via `SET ... PX lockout_ms`.
- **Key Hygiene:** Raw API tokens, session cookies, IP addresses, and usernames are never stored in Redis keys; every key segment is hashed with a 24-hex SHA-256 prefix (`_hash_key_part()`).
- **Distributed Brute-Force Lockout (`_LUA_CHECK_LOCKOUT_SCRIPT`, `_LUA_RECORD_AUTH_FAILURE_SCRIPT`):** Tracks failures across replicas and clears both failure/lockout keys atomically upon successful login.

---

## 3. Endpoint-Specific Limits & Configuration

All buckets are overridable via environment variables (`RATE_LIMIT_<BUCKET>_MAX`, `RATE_LIMIT_<BUCKET>_WINDOW_SECONDS`) and documented in [`.env.example`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/.env.example):

| Category | Bucket Name | Default Limit / Window | Protected Endpoints |
|---|---|---:|---|
| **Authentication** | `auth_login` | `10 / 60s` | `POST /api/v1/auth/login` (+ `5`-failure / `60s` lockout) |
| **Authentication** | `auth_session` | `15 / 60s` | `POST /api/v1/auth/session` (+ `5`-failure / `60s` lockout) |
| **Authentication** | `auth_status` | `120 / 60s` | `GET /api/v1/auth/status` |
| **Call Ingestion** | `ingest` | `300 / 60s` | `POST /api/v1/calls` |
| **Call Ingestion** | `bulk_ingest` | `60 / 60s` | `POST /api/v1/calls/bulk` |
| **Call Ingestion** | `upload` | `20 / 60s` | `POST /api/v1/calls/upload` |
| **Sensitive Ops** | `review_action` | `120 / 60s` | `POST /api/v1/reviews/calls/{id}`, `/escalations/{id}`, `/assign` |
| **Sensitive Ops** | `users_admin` | `30 / 60s` | `POST`/`PATCH`/`DELETE` `/api/v1/users*` |
| **Sensitive Ops** | `policy_write` | `20 / 60s` | `POST /api/v1/policies` |
| **Sensitive Ops** | `call_retry` | `60 / 60s` | `POST /api/v1/calls/{id}/retry` |
| **Sensitive Ops** | `reports_export` | `30 / 60s` | `GET /api/v1/reports/export` |
| **Read-Heavy** | `audit_verify` | `12 / 60s` | `GET /api/v1/audit/verify` (heavy cryptographic ledger scan) |
| **Read-Heavy** | `analytics_read` | `180 / 60s` | `GET /api/v1/analytics/overview`, `/agents` |
| **Read-Heavy** | `reports_read` | `120 / 60s` | `GET /api/v1/reports/summary` |
| **Read-Heavy** | `calls_read` | `240 / 60s` | `GET /calls*`, `/violations`, `/audit/logs`, `/reviews/*`, `/system/performance`, `/users`, `/policies*` |

---

## 4. Identity & Reverse Proxy Trust Rules

- **Identity Isolation (`rate_limit_identity_from_request`):**
  - Token-authenticated callers (`user_bearer` or bootstrap token) key by hashed scoped token/session (`tok:<hash>`), isolating distinct credentials and distinct users.
  - Session-cookie callers (`user_cookie`) key by hashed `user_id` (`usr:<hash>`), isolating individual users behind shared NAT.
  - Unauthenticated endpoints (`auth_*`) and unauthenticated callers key by hashed trusted client IP (`ip:<hash>`).
- **Proxy Header Trust (`client_identifier_from_request`):**
  - `X-Forwarded-For` and `X-Real-IP` are **ignored** unless `request.client.host` falls within `TRUSTED_PROXY_CIDRS` (empty by default).
  - When behind a trusted proxy CIDR, `X-Forwarded-For` is walked **right-to-left**, skipping configured proxy hops so attacker-injected leftmost entries cannot spoof identity.

---

## 5. Tiered Redis Failure Policy (Outage Resilience vs. Security)

When Redis is unreachable (`RATE_LIMIT_BACKEND=redis`), requests time out quickly (`0.35s` socket timeout with `2.0s` circuit-breaker cooldown) and apply bucket-appropriate policies without leaking Redis internals:
1. **Fail-Closed (`HTTP 503`, `Retry-After: 5`, `X-RateLimit-Mode: fail-closed`):** Applied to `users_admin`, `policy_write`, and `audit_verify` (`RATE_LIMIT_FAIL_CLOSED_BUCKETS`) so Redis downtime never allows privilege changes, policy writes, or expensive ledger verification DoS.
2. **Conservative Strict Local Protection (`degraded-local-strict`):** Applied to `auth_login`, `auth_session`, `auth_status`, and brute-force lockouts (`ceil(limit / 2)` + local `AUTH_FAILURE_THRESHOLD`) so authentication abuse is still blocked locally without locking out the entire login surface during brief Redis restarts.
3. **Throttled Emergency Cap (`degraded-local-throttled`):** Applied to `ingest`, `bulk_ingest`, `upload`, `call_retry`, `review_action`, and `reports_export` (`ceil(limit / 4)`) to prevent database overload during transient cache/broker interruption.
4. **Degraded Local Fallback (`degraded-local`):** Applied to non-sensitive dashboard read endpoints (`analytics_read`, `reports_read`, `calls_read`) so monitoring stays available.

---

## 6. HTTP Response Behavior

Middleware in [`main.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/main.py) attaches `RateLimit-Limit`, `RateLimit-Remaining`, and `RateLimit-Reset` to all rate-limited responses. On limit/lockout breach, HTTP `429` includes `Retry-After`, `RateLimit-Limit`, `RateLimit-Remaining: 0`, and `RateLimit-Reset`. HTTP `401` (unauthenticated) and HTTP `403` (unauthorized) responses remain preserved cleanly within quotas.

---

## 7. Live Redis Outage & Recovery Results

Tested directly against the Docker stack (`http://localhost:3000`, `docker compose stop redis` -> probe -> `docker compose start redis`):
- **During Redis Stop:**
  - `GET /api/v1/audit/verify`: **`503`** (`X-RateLimit-Mode: fail-closed`)
  - `POST /api/v1/policies`: **`503`**
  - `GET /api/v1/analytics/overview`: **`200`** (`X-RateLimit-Mode: degraded-local`)
  - `POST /api/v1/auth/login` (bad credentials): **`401`** (`X-RateLimit-Mode: degraded-local-strict`)
- **After Redis Start & 3s Recovery Wait:**
  - `GET /api/v1/audit/verify`: **`200`** (`verified: true`, `X-RateLimit-Mode` cleared, `RateLimit-Remaining: 11`).

---

## 8. Live Multi-Replica Test Evidence

Verified against two live Docker backend processes sharing `redis://redis:6379/0` (`backend-1` via `http://localhost:3000` Nginx + ephemeral `vg-replica-2` on `http://127.0.0.1:18001`):
- Sent `20` alternating `POST /api/v1/calls/upload` requests (`10` to Replica 1, `10` to Replica 2): `RateLimit-Remaining` decremented monotonically `[19, 18, ..., 1, 0]` across both instances.
- Request #21 on Replica 2 returned **`429`** with `RateLimit-Remaining: 0` and `Retry-After: 60`.
- Also verified via `test_real_redis_atomic_concurrency_multi_instance_expiry_and_key_hygiene`: 20 concurrent threads via `threading.Barrier` against `limit=5` yielded **exactly `5` allowed and `15` HTTP `429`**, zero raw tokens in Redis keys, and clean TTL expiry.

---

## 9. Performance & Resource Measurements

Measured inside `backend` container against real `redis:7-alpine` (`redis://redis:6379/2`):
- **In-Memory Sliding Window (1,000 ops):** mean `0.0099 ms`, `p50 = 0.0051 ms`, `p95 = 0.0127 ms`, `p99 = 0.0789 ms`.
- **Redis Lua Atomic Sliding Window (1,000 ops after 20 warm-up):** mean **`0.5764 ms`**, `p50 = 0.4894 ms`, `p95 = 0.9647 ms`, `p99 = 1.4733 ms` (`1,731.4 ops/s` sequential single-thread throughput; ~1.7% of a typical `30–50 ms` PostgreSQL write).
- **Redis Memory Usage:** Adding `2,021` active sliding-window ZSET keys increased Redis `used_memory` by `447,384 bytes` (**`~221.4 bytes/key`**), bounded by automatic `PEXPIRE`.

---

## 10. Regression Verification & Limitations

### Verification Results (PASS / FAIL / NOT VERIFIED)

| Check / Suite | Scope | Status | Observed Result |
|---|---|---|---|
| Full backend Pytest suite (`.venv`) | `pytest backend/tests -q` | **PASS** | `94 passed, 11 skipped` (the `11` skipped are live PG/Redis container tests) |
| Live Redis distributed rate-limit suite | Docker `backend` (`TEST_REDIS_URL=redis://redis:6379/2`) | **PASS** | `6 passed in 6.83s` |
| Live multi-replica HTTP quota sharing | `backend-1` (`:3000`) + `vg-replica-2` (`:18001`) | **PASS** | Shared `20`-req counter `[19, 18, ..., 1, 0]`, 21st rejected `429` |
| Live Redis stop/start outage recovery | Docker `redis` stop + `start` against `:3000` | **PASS** | Fail-closed `503` on sensitive, `200` read fallback, automatic recovery |
| PG audit immutability suite | Docker `migrate` (disposable PG DBs + live catalog) | **PASS** | `5 passed in 5.06s` |
| PG concurrency & RBAC suite (`voiceguard_app`) | Docker `backend` container | **PASS** | `6 passed, 4 skipped in 18.68s` |
| Full-stack Playwright E2E (`http://localhost:3000`) | Headless Chrome (`frontend/tests/e2e.spec.ts`) | **PASS** | `1 passed` (`26.6s` test / `31.6s` total) |
| Docker 100-call sample evaluation | `scripts/run_sample_eval.py --base-url http://localhost:3000` | **PASS** | `audit_verified: True` (`141,414` events), `6.289s` |
| Docker non-root & health check | `docker compose ps` + `id` | **PASS** | All 5 containers `healthy`; `backend` & `worker` `uid=10001(voiceguard)` |
| Live external LLM API rate interaction | `LLM_PROVIDER=fallback` | **NOT VERIFIED** | External `LLM_API_KEY` not configured |

### Remaining Limitations
1. **Docker Desktop Port 8000 Windows Binding:** On this host, direct IPv4 requests to `127.0.0.1:8000` hit a host-local socket listener (`PID 33272`), while `http://localhost:3000` (Nginx) routes cleanly into Docker `backend-1`. Production deployments should terminate traffic behind an explicit reverse proxy configured in `TRUSTED_PROXY_CIDRS` and avoid exposing direct app ports alongside TLS proxies.
2. **In-Memory Fallback During Extended Redis Outages:** During a Redis outage, strict local fallback protects single-node auth/ingestion without total downtime, but multi-replica limits become per-replica until Redis reconnects (except fail-closed `users_admin`, `policy_write`, `audit_verify`, which reject with `503`).
