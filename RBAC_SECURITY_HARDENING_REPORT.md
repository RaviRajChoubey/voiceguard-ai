# VoiceGuard AI — RBAC & API Security Hardening Report

**Date**: 2026-12-06  
**Scope**: Comprehensive deny-by-default Role-Based Access Control (`ADMIN`, `REVIEWER`, `ANALYST`, `AUDITOR`), object-level reviewer assignment isolation, user/session database schema & Alembic migration (`8f4b2c1d9e03`), sliding-window rate limiting & brute-force lockout, upload & validation hardening, and frontend role/route authorization.

---

## 1. Existing Security Gaps Discovered

Audit of `backend/app/core/security.py`, `backend/app/api/v1/*.py`, `backend/app/main.py`, `backend/app/services/review_service.py`, and `frontend/src/` revealed:

1. **Flat All-or-Nothing Authorization**: Only a single shared `API_ACCESS_TOKEN` checked via `verify_optional_api_token`; any authenticated caller could execute administrative actions (create policies, resolve any escalation, upload bulk files, retry calls, export reports).
2. **No User, Role, or Revocable Session Store**: No `user_accounts` or `user_sessions` models existed; operator sessions used a non-expiring static HMAC token without server-side revocation or per-user credential verification.
3. **Missing Object-Level Assignment Ownership (IDOR Risk)**: `EscalationRecord` stored only a display string (`assigned_to`) with no `assigned_reviewer_id`, allowing any caller to inspect or resolve another reviewer's assigned escalation.
4. **Spoofable Audit Actor Attribution**: `main.py`'s `RequestValidationError` handler trusted unauthenticated/client-supplied `x-actor` headers, and non-admin callers could supply arbitrary `reviewer_id` values.
5. **No Auth Brute-Force Lockout or Mutation/Upload Rate Limiting**: `/auth/session`, ingestion, and export endpoints lacked sliding-window rate limits (`429`) or repeated-failure lockouts.
6. **Upload Validation Gaps**: `upload_calls_file` checked extensions and 10 MB payload size, but lacked MIME allowlist validation, binary null-byte/UTF-8 rejection, filename sanitization, and record-count caps.
7. **Frontend Lacked Role Awareness**: `Layout.tsx` and `App.tsx` showed all 9 views and ingestion/policy mutation buttons regardless of role, and fired background telemetry fetches on mount without checking permissions.

---

## 2. Implemented Roles and Permissions

Defined centrally in [`backend/app/core/rbac.py`](backend/app/core/rbac.py) (`Role` and `Permission` enums, deny-by-default `ROLE_PERMISSIONS`):

- **`ADMIN`**: All `18` platform permissions (`auth:me`, `users:manage`, `calls:read`, `calls:ingest`, `calls:retry`, `violations:read`, `reviews:read`, `reviews:write`, `escalations:resolve`, `escalations:assign`, `policies:read`, `policies:write`, `audit:read`, `audit:verify`, `analytics:read`, `system:read`, `reports:read`, `reports:export`).
- **`REVIEWER`**: `auth:me`, `analytics:read`, `calls:read`, `violations:read`, `reviews:read`, `reviews:write`, `escalations:resolve` *(restricted to unassigned or self-assigned cases)*, `policies:read`.
- **`ANALYST`**: Strictly read-only across `auth:me`, `analytics:read`, `calls:read`, `violations:read`, `policies:read`, `system:read`, `reports:read`, `reports:export`.
- **`AUDITOR`**: Strictly read-only across `auth:me`, `audit:read`, `audit:verify`, `reports:read`, `reports:export`.

---

## 3. Endpoint Permission Matrix

| Endpoint(s) | Method(s) | Required Permission | Allowed Roles | Notes |
|---|---|---|---|---|
| `/health` | `GET` | *(Public)* | All | Returns DB connectivity only; no secrets |
| `/api/v1/auth/status`, `/session`, `/login` | `GET`, `POST`, `DELETE` | *(Public auth endpoints)* | All | Rate-limited + brute-force locked (`429`); `DELETE` revokes DB session & clears cookie |
| `/api/v1/auth/me` | `GET` | Authenticated (`auth:me`) | `ADMIN`, `REVIEWER`, `ANALYST`, `AUDITOR` | Returns caller identity, role, and permissions (`401` if unauth) |
| `/api/v1/users`, `/users/{id}/role`, `/status`, `/tokens`, `/users/sessions/{id}` | `GET`, `POST`, `PATCH`, `DELETE` | `users:manage` | `ADMIN` | Blocks self-role modification & self-deactivation (`403`); `extra="forbid"` |
| `/api/v1/calls`, `/calls/bulk`, `/calls/upload` | `POST` | `calls:ingest` | `ADMIN` | Rate-limited (`ingest`/`upload`), strict upload validation |
| `/api/v1/calls/{id}/retry` | `POST` | `calls:retry` | `ADMIN` | Rate-limited (`sensitive`) |
| `/api/v1/calls`, `/calls/{id}` | `GET` | `calls:read` | `ADMIN`, `REVIEWER`, `ANALYST` | Intentionally shared read scope for ops, review, & triage; `AUDITOR` denied (`403`) |
| `/api/v1/violations` | `GET` | `violations:read` | `ADMIN`, `REVIEWER`, `ANALYST` | Read-only finding search |
| `/api/v1/reviews/queue`, `/history` | `GET` | `reviews:read` | `ADMIN`, `REVIEWER` | Queue filters out escalations assigned to *other* reviewers for `REVIEWER` |
| `/api/v1/reviews/calls/{id}` | `POST` | `reviews:write` | `ADMIN`, `REVIEWER` | Enforces object-level assignment check (`403` on foreign-assigned calls) |
| `/api/v1/reviews/escalations/{id}` | `POST` | `escalations:resolve` | `ADMIN`, `REVIEWER` | Enforces `assigned_reviewer_id` ownership (`403`) + escalation concurrency locks |
| `/api/v1/reviews/escalations/{id}/assign` | `POST` | `escalations:assign` | `ADMIN` | Assigns escalation exclusively to valid active `REVIEWER`/`ADMIN` |
| `/api/v1/policies`, `/policies/active` | `GET` | `policies:read` | `ADMIN`, `REVIEWER`, `ANALYST` | Intentionally shared read visibility of active rules |
| `/api/v1/policies` | `POST` | `policies:write` | `ADMIN` | Mandatory invariants remain un-bypassable |
| `/api/v1/audit/logs` | `GET` | `audit:read` | `ADMIN`, `AUDITOR` | Strictly append-only; no mutation endpoints exist |
| `/api/v1/audit/verify` | `GET` | `audit:verify` | `ADMIN`, `AUDITOR` | Verifies SHA-256 hash chain |
| `/api/v1/analytics/overview`, `/agents` | `GET` | `analytics:read` | `ADMIN`, `REVIEWER`, `ANALYST` | Shared operational telemetry |
| `/api/v1/system/performance` | `GET` | `system:read` | `ADMIN`, `ANALYST` | Worker & latency telemetry |
| `/api/v1/reports/summary`, `/export` | `GET` | `reports:read` / `reports:export` | `ADMIN`, `ANALYST`, `AUDITOR` | Masked PII CSV export; rate-limited (`sensitive`) |

---

## 4. Authentication and Authorization Architecture

- **Credentials & Hashing**: Passwords hashed via standard-library PBKDF2-HMAC-SHA256 (`210,000` iterations, 16-byte `secrets.token_hex` salt) and verified via `hmac.compare_digest`. Issued session/API tokens (`secrets.token_urlsafe(32)`) are stored strictly as SHA-256 digests (`user_sessions.token_hash`).
- **Bootstrap & Multi-User Compatibility**: `API_ACCESS_TOKEN` authenticates the initial `ADMIN` operator (`bootstrap-admin`) so automation, Docker Compose, and `API_ACCESS_TOKEN` workflows remain functional without hardcoded database passwords. Administrators create named RBAC accounts via `/api/v1/users`.
- **Expiration & Revocation**: `UserSession` records expire (`8h` web sessions, configurable `1..720h` API tokens) and support immediate revocation via `DELETE /api/v1/auth/session`, `DELETE /api/v1/users/sessions/{id}`, or user deactivation (`is_active=false`). Bootstrap session cookies now carry HMAC-signed expiration timestamps (`ttl_seconds`).
- **Validation Handler Enforcement**: `main.py`'s `RequestValidationError` handler checks authentication (`401`) and RBAC write permissions (`403`) before writing `AuditLog` entries or returning `422` validation diagnostics, using verified `principal.username` rather than `x-actor`.

---

## 5. Security Vulnerabilities Addressed

- Broken / missing function-level access control → centralized `require_permission(Permission)` dependency (`403 Forbidden`).
- Cross-reviewer IDOR on escalations and call reviews → `EscalationRecord.assigned_reviewer_id` scoping + `EscalationAccessDeniedError` (`403 Forbidden`).
- Self-privilege modification & mass assignment → explicit self-modification block (`403`) + `ConfigDict(extra="forbid")` on user/auth/policy schemas + server-side actor/reviewer attribution.
- Brute-force & DoS exposure → per-IP/username failed-login lockout (`5` failures → `60s` HTTP `429`) + sliding-window rate limits on `auth`, `ingest`, `upload`, and `sensitive` endpoints.
- Malicious/malformed file uploads → MIME allowlist (`text/csv`, `application/json`, `application/x-ndjson`, `text/plain`, etc.), null-byte rejection, UTF-8 check, `MAX_UPLOAD_BYTES = 10 MB`, `MAX_UPLOAD_RECORDS = 5000`, sanitized basename.
- Frontend unauthorized UI exposure & hash navigation bypass → role-filtered sidebar (`Layout.tsx`), disabled/hidden mutation actions (`PolicyManagement.tsx`, `Reports.tsx`), guarded telemetry hooks, and explicit `403 Forbidden` page block (`rbac-access-denied` in `App.tsx`).

---

## 6. Database Migration Details

- **Revision**: `8f4b2c1d9e03_rbac_users_sessions` (parent: `7c3a8d1b5e92`).
- **Schema Additions** (zero destructive changes; existing calls/policies/escalations/audits preserved):
  - `user_accounts` (`id`, `username`, `email`, `full_name`, `role` with `ck_user_role_valid`, `password_hash`, `is_active`, timestamps).
  - `user_sessions` (`id`, `user_id` FK `CASCADE`, unique `token_hash`, `token_type`, `label`, `is_revoked`, `expires_at`, timestamps).
  - `escalation_records.assigned_reviewer_id` (nullable `String(128)`, indexed).
- **Safe Default for Existing Data**: Existing `escalation_records` default `assigned_reviewer_id = NULL` (pool-unassigned), keeping prior seeded and live escalations actionable by permitted `REVIEWER` / `ADMIN` accounts without breaking historical rows.
- **Verified**:
  - Offline PostgreSQL DDL compilation (`test_postgres_offline_migration_sql_compilation` — **PASS**).
  - Live PostgreSQL 16 upgrade in Docker `migrate-1` (`7c3a8d1b5e92 -> 8f4b2c1d9e03` — **PASS**).
  - Downgrade script defined in `8f4b2c1d9e03` (`downgrade()`), though live `alembic downgrade` was **NOT VERIFIED** against production `pgdata` to preserve live state.

---

## 7. Tests Executed with Exact Results

| Test / Check | Status | Observed Result |
|---|---|---|
| Backend regression + RBAC suite (`.\.venv\Scripts\pytest.exe backend/tests -q`, SQLite WAL) | **PASS** | **`89 passed, 5 skipped, 2 warnings in 46.16s`** (6 new tests in `test_rbac_security.py`, 7 in `test_escalation_hardening.py`, 30 in `test_invariant_enforcement.py`, 8 migration tests, 6 production security tests, etc.; 5 skipped are PostgreSQL-only tests). |
| PostgreSQL 16 concurrency & RBAC suites (inside Docker `backend` -> `postgres:16-alpine` v16.16) | **PASS** | **`5 passed, 2 warnings in 1.71s`** (`test_escalation_postgres_concurrency.py` 4/4 + `test_rbac_postgres.py` 1/1). |
| Frontend production build (`cd frontend; npm run build`) | **PASS** | **`✓ built in 13.70s`** (zero TypeScript or Vite errors). |
| Local Playwright E2E (`python scripts/run_e2e.py`) | **PASS** | **`1 passed (10.7s)`** (`7.2s` test duration; covers `ADMIN` + `AUDITOR` login, nav hiding, `#policies` 403 block). |
| Live Docker Playwright E2E (`python scripts/run_e2e.py --live-url http://localhost:3000`) | **PASS** | **`1 passed (15.8s)`** (`13.1s` test duration; isolated `CALL-E2E-PW-*` & `e2e.auditor.*` cleaned up with `audit_verified: True`). |
| Docker sample evaluation (`python scripts/run_sample_eval.py --base-url http://localhost:3000 --count 100`) | **PASS** | `status: PASS`, `database_dialect=postgresql`, `celery_eager_mode=False`, `worker_completion_sec=0.04`, `total_elapsed_sec=0.669`, `calls_analyzed=145`, `audit_verified=True` (`481` events). |
| Docker container health & non-root worker | **PASS** | `postgres`, `redis`, `backend`, `worker` (`uid=10001(voiceguard)`), and `frontend` all `healthy`; Celery `ready` without `SecurityWarning`. |
| Alembic `downgrade` on live PostgreSQL & Nginx multi-worker distributed stress test | **NOT VERIFIED** | Downgrade not executed on `pgdata` to preserve live records; distributed stress load > 100 calls not executed. |

---

## 8. Remaining Risks and Unverified Items

1. **In-Memory Rate Limiter Scope**: `backend/app/core/rate_limit.py` tracks sliding windows per backend process; multi-replica backend scaling would benefit from Redis-backed rate counters.
2. **Audit/Users UI Pagination & Revocation UI**: Admins can issue one-time tokens and toggle/disable users (which revokes all active sessions) in UI, while individual `DELETE /api/v1/users/sessions/{id}` revocation is currently exposed as a backend API endpoint rather than a dedicated UI table row.
3. **Host Local Listener on Port 8000**: An older local process remains bound to IPv4 `127.0.0.1:8000` on this host; `http://localhost:3000` routes cleanly through Nginx to the Docker stack.
4. **Live Alembic Downgrade**: `8f4b2c1d9e03` downgrade path was written cleanly but **NOT VERIFIED** against PostgreSQL (`upgrade` verified cleanly).
