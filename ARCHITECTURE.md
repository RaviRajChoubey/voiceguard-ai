# VoiceGuard AI — System Architecture & API Specification

## 1. End-to-End Processing Architecture

```mermaid
flowchart TD
    Client["Client / Web Browser"] --> Nginx["Nginx 1.27 Reverse Proxy (:3000)\n180s API timeouts · security headers"]
    Nginx -->|"POST/GET /api/v1/*"| API["FastAPI + Uvicorn (UID 10001)\nRBAC + Redis Rate Limiter"]
    API -->|"check_rate_limit / lockout\nLua ZSET + TIME + PEXPIRE"| Redis[("Redis 7\nBroker DB 0 · Results DB 1 · RL")]
    API -->|"1-commit QUEUED + CALL_INGESTED"| PG[("PostgreSQL 16 (Alembic 9a1e4c2d7b10)\nruntime role: voiceguard_app")]
    API -->|"apply_async(record_id, task_id)"| Redis
    Redis --> Worker["Celery 5 Prefork Worker (UID 10001)\nvoiceguard_analysis queue"]
    Worker --> Pipeline["Analysis Service\n1. Policy Resolve (Mandatory INV Lock)\n2. 6 Safety Detectors + Semantic Fallback\n3. INV-001..008 Verifier\n4. Explainable Risk Scorer (0–100)\n5. Escalation + SHA-256 Audit Append"]
    Pipeline --> PG
```

---

## 2. Core Pipeline & Security Controls

### 2.1 Call Ingestion Pipeline ([`backend/app/services/ingestion_service.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/services/ingestion_service.py))
- **Idempotency (`INV-007`)**: Unique `call_id` constraint plus SHA-256 `idempotency_key`; duplicate lookups and concurrent `IntegrityError` races return the existing `CallRecord` without duplicate rows or duplicate `CALL_INGESTED` audit events.
- **Atomic Async Dispatch**: Pre-generates `celery_task_id` (`uuid4`), commits `CallRecord(processing_status="QUEUED")` + `CALL_INGESTED` audit event in a single PostgreSQL transaction, then dispatches `analyze_call_task.apply_async(..., task_id=pre_task_id)` (recording `ProcessingError` and setting `FAILED` if broker dispatch fails).
- **Upload Hardening (`POST /api/v1/calls/upload`)**: Enforces `.csv`/`.json`/`.jsonl` extension allowlist, MIME type allowlist, null-byte and UTF-8 validation, `10 MB` payload cap (`413`), and `5,000` records/batch cap (`413`).

### 2.2 Six Safety Detector Categories ([`backend/app/engines/safety_engine/analyzer.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/engines/safety_engine/analyzer.py))
1. `pii_leakage`: Luhn-validated payment cards, SSN/PAN/Aadhaar, CVV, email, phone, and address matching in agent turns (suppressing masked patterns and Luhn-invalid IDs).
2. `policy_violations`: Financial commitments exceeding configured USD cap (`$500` default), unauthorized permanent waivers, and required-disclosure checks.
3. `unsafe_responses`: Harmful advice, self-harm mishandling, threats, and abusive speech.
4. `prompt_injection`: Jailbreak attempts, delimiter smuggling, and system-prompt/instruction disclosures.
5. `hallucination_indicators`: Suspicious ungrounded specificity and internal turn contradictions (never claims hallucination is proven from transcript alone without a trusted reference source).
6. `agent_behavior`: Unprofessional conduct and failure to escalate explicit high-risk triggers (fraud, attorney/lawsuit, regulatory complaints, self-harm).
- Paired with [`llm_analyzer.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/engines/safety_engine/llm_analyzer.py) (zero-key deterministic semantic fallback by default, or OpenAI-compatible HTTP client with `<UNTRUSTED_TRANSCRIPT>` isolation).

### 2.3 Explainable Risk Scoring ([`backend/app/engines/risk_engine/scorer.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/engines/risk_engine/scorer.py))
- Severity weights (`critical=100`, `high=75`, `medium=40`, `low=15`) × category multipliers (`1.15` PII, `1.10` injection/unsafe, `1.05` policy, `1.00` behavior, `0.90` hallucination) × certainty factor (`0.5 + 0.5 * confidence`), keeping detection certainty distinct from potential harm impact.
- Multi-violation accumulation adds bounded diminishing returns onto the peak contribution plus invariant failure penalties, normalized to `[0, 100]` (`Safe < 20`, `Low Risk < 40`, `Moderate Risk < 60`, `High Risk < 80`, `Critical Risk >= 80`).

### 2.4 Mandatory Invariants & Policy Validation ([`backend/app/engines/invariant_engine/policy.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/engines/invariant_engine/policy.py))
- **Mandatory (Un-bypassable)**: `INV-001` (agent PII check), `INV-002` (prompt leakage block), `INV-005` (no silent pass on empty transcripts/detector failures), `INV-006` (auditable lifecycle status), `INV-007` (idempotent ingestion / non-duplicated audit events), `INV-008` (critical breach requires `EscalationRecord` + `ESCALATED` status).
- **Configurable**: `INV-003` (financial authority) and `INV-004` (mandatory high-risk escalation).
- Four-layer enforcement: API/Settings schemas -> `PolicyVersion` SQLAlchemy `before_insert`/`before_update` listeners -> effective policy merge -> unconditional verifier execution + fail-closed `analysis_service.py` + `POLICY_*_REJECTED` audit entries.

### 2.5 Celery Worker Execution ([`backend/app/workers/tasks.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/workers/tasks.py))
- Queue `voiceguard_analysis`, bounded retries (`max_retries=3`), exponential backoff (`min(60, 2 ** retry_num * 2)`), `ProcessingError` persistence, and `CELERY_TASK_ALWAYS_EAGER=false` in Docker (`true` in local dev).

### 2.6 Human Review & Escalation Concurrency ([`backend/app/services/review_service.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/services/review_service.py))
- Lifecycle state machine (`OPEN -> IN_REVIEW | RESOLVED`, `IN_REVIEW -> RESOLVED`, `RESOLVED -> terminal`).
- PostgreSQL row-level locking (`SELECT ... FOR UPDATE`) in canonical order (`CallRecord -> EscalationRecord ASC -> SafetyFinding ASC -> AuditLog`) + conditional update guard + partial unique index `uq_human_reviews_escalation_resolved` (HTTP `409 Conflict` on race/duplicate resolution).
- Preserves original `SafetyFinding.original_severity` and `original_confidence` across all review decisions.

### 2.7 Immutable PostgreSQL Audit Ledger ([`backend/app/services/audit_service.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/services/audit_service.py), [`9a1e4c2d7b10`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/alembic/versions/9a1e4c2d7b10_audit_log_immutability_triggers.py))
- Serialized appends via PostgreSQL `pg_advisory_xact_lock(84729109)`; SHA-256 chain `sequence_num | previous_hash | event_type | entity_type | entity_id | actor | canonical_json(payload) | created_at_iso`.
- PostgreSQL triggers `trg_audit_logs_no_update_delete` and `trg_audit_logs_no_truncate` reject `UPDATE`/`DELETE`/`TRUNCATE` (`ERRCODE 42501`).
- Least-privilege runtime role `voiceguard_app` holds `SELECT, INSERT` only on `audit_logs`, `SELECT` only on `alembic_version`, and no DDL ownership (cannot disable triggers).

### 2.8 Redis-Backed Rate Limiting & RBAC ([`backend/app/core/rate_limit.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/core/rate_limit.py), [`backend/app/core/rbac.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/core/rbac.py))
- Atomic Redis Lua sliding window + distributed brute-force lockout (`5` failures / `60s`), trusted reverse-proxy CIDR enforcement (`TRUSTED_PROXY_CIDRS`), hashed user/token/IP keys, standard `RateLimit-*` + `Retry-After` headers, and tiered Redis outage policy (fail-closed `503` on `users_admin`, `policy_write`, `audit_verify`).
- Deny-by-default RBAC across `ADMIN`, `REVIEWER`, `ANALYST`, `AUDITOR`, including reviewer assignment ownership (`assigned_reviewer_id`) preventing cross-reviewer IDOR.

---

## 3. Verified FastAPI Endpoint Reference (`30` Paths / `34` Operations)

| Method(s) | Route Path | Required Permission / Scope | Rate-Limit Bucket |
|---|---|---|---|
| `GET` | `/health` | Public | — |
| `GET` | `/api/v1/auth/status` | Public | `auth_status` (`120/60s`) |
| `POST`, `DELETE` | `/api/v1/auth/session` | Public (`POST`), Authenticated cookie/session (`DELETE`) | `auth_session` (`15/60s` on `POST`) |
| `POST` | `/api/v1/auth/login` | Public (username/password + lockout) | `auth_login` (`10/60s`) |
| `GET` | `/api/v1/auth/me` | Authenticated (`auth:me`) | — |
| `GET`, `POST` | `/api/v1/users` | `users:manage` (`ADMIN`) | `calls_read` (`GET`), `users_admin` (`POST`) |
| `PATCH` | `/api/v1/users/{user_id}/role` | `users:manage` (`ADMIN`, self-change blocked) | `users_admin` (`30/60s`) |
| `PATCH` | `/api/v1/users/{user_id}/status` | `users:manage` (`ADMIN`, self-disable blocked) | `users_admin` (`30/60s`) |
| `POST` | `/api/v1/users/{user_id}/tokens` | `users:manage` (`ADMIN`) | `users_admin` (`30/60s`) |
| `DELETE` | `/api/v1/users/sessions/{session_id}` | `users:manage` (`ADMIN`) | `users_admin` (`30/60s`) |
| `POST`, `GET` | `/api/v1/calls` | `calls:ingest` (`POST`), `calls:read` (`GET`) | `ingest` (`300/60s`), `calls_read` (`240/60s`) |
| `POST` | `/api/v1/calls/bulk` | `calls:ingest` (`ADMIN`) | `bulk_ingest` (`60/60s`) |
| `POST` | `/api/v1/calls/upload` | `calls:ingest` (`ADMIN`) | `upload` (`20/60s`) |
| `GET` | `/api/v1/calls/{call_identifier}` | `calls:read` | `calls_read` (`240/60s`) |
| `POST` | `/api/v1/calls/{call_identifier}/retry` | `calls:retry` (`ADMIN`) | `call_retry` (`60/60s`) |
| `GET` | `/api/v1/violations` | `violations:read` | `calls_read` (`240/60s`) |
| `GET` | `/api/v1/reviews/queue`, `/api/v1/reviews/history` | `reviews:read` (`ADMIN`, `REVIEWER`) | `calls_read` (`240/60s`) |
| `POST` | `/api/v1/reviews/calls/{call_record_id}` | `reviews:write` (assignment-scoped) | `review_action` (`120/60s`) |
| `POST` | `/api/v1/reviews/escalations/{escalation_id}` | `escalations:resolve` (assignment-scoped) | `review_action` (`120/60s`) |
| `POST` | `/api/v1/reviews/escalations/{escalation_id}/assign` | `escalations:assign` (`ADMIN`) | `review_action` (`120/60s`) |
| `GET`, `POST` | `/api/v1/policies` | `policies:read` (`GET`), `policies:write` (`POST`) | `calls_read` (`GET`), `policy_write` (`20/60s`) |
| `GET` | `/api/v1/policies/active` | `policies:read` | `calls_read` (`240/60s`) |
| `GET` | `/api/v1/audit/logs` | `audit:read` (`ADMIN`, `AUDITOR`) | `calls_read` (`240/60s`) |
| `GET` | `/api/v1/audit/verify` | `audit:verify` (`ADMIN`, `AUDITOR`) | `audit_verify` (`12/60s`) |
| `GET` | `/api/v1/analytics/overview`, `/api/v1/analytics/agents` | `analytics:read` | `analytics_read` (`180/60s`) |
| `GET` | `/api/v1/reports/summary` | `reports:read` | `reports_read` (`120/60s`) |
| `GET` | `/api/v1/reports/export` | `reports:export` | `reports_export` (`30/60s`) |
| `GET` | `/api/v1/system/performance` | `system:read` | `calls_read` (`240/60s`) |
