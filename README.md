# VoiceGuard AI — Autonomous Voice Agent Safety & Invariant Verification Platform

**Yubi Engineering Campus Challenge — Problem Statement 4**

VoiceGuard AI is an autonomous voice-agent safety verification, policy enforcement, human-review escalation, and tamper-evident compliance auditing platform built to continuously evaluate high-volume customer-support and financial voice interactions.

---

## 1. Problem Statement & Core Features

Autonomous voice agents executing high-volume lending, collections, and support calls risk exposing PII (payment cards, SSNs, PAN/Aadhaar, contact info), leaking system prompts under jailbreak attempts, making unauthorized financial commitments, producing unverified claims, and failing to escalate fraud or legal incidents. Relying purely on probabilistic LLM checks creates non-deterministic blind spots and weak compliance guarantees.

VoiceGuard AI solves this with:
- **6 Safety Detector Categories + Semantic Fallback**: `pii_leakage` (Luhn PAN validation + masked false-positive suppression), `policy_violations` (unauthorized USD commitments/waivers), `unsafe_responses`, `prompt_injection`, `hallucination_indicators` (never claims hallucination is proven solely from transcripts without reference data), and `agent_behavior`, plus an optional OpenAI-compatible LLM analyzer (`LLM_PROVIDER=fallback` by default).
- **Non-Bypassable Mandatory Invariants (`INV-001`–`INV-008`)**: Enforces `INV-001`, `INV-002`, `INV-005`, `INV-006`, `INV-007`, and `INV-008` unconditionally across settings, ORM listeners, and strict per-call overrides; `INV-003` and `INV-004` are policy-configurable. Rejects tampered configs fail-closed (`422` / `FAILED`) with `POLICY_*_REJECTED` audit logs.
- **PostgreSQL Row-Level Escalation Concurrency**: Serializes human-review and escalation state transitions (`OPEN -> IN_REVIEW -> RESOLVED`) via `SELECT ... FOR UPDATE` and unique partial index `uq_human_reviews_escalation_resolved`.
- **Database-Enforced Immutable Audit Ledger**: Chains `audit_logs` via SHA-256 + `pg_advisory_xact_lock`, guarded on PostgreSQL by `BEFORE UPDATE/DELETE/TRUNCATE` triggers (`9a1e4c2d7b10`) and least-privilege runtime role `voiceguard_app` (`SELECT, INSERT` only on `audit_logs`).
- **Redis-Backed Distributed Rate Limiting & RBAC**: Atomic Redis Lua sliding-window counters, `5`-failure brute-force lockouts, trusted reverse-proxy CIDR extraction (`TRUSTED_PROXY_CIDRS`), hashed user/token/IP identities, and deny-by-default RBAC (`ADMIN`, `REVIEWER`, `ANALYST`, `AUDITOR`) across 10 React dashboard views.

---

## 2. System Architecture (Mermaid)

```mermaid
flowchart TD
    UI["React 19 + TypeScript Dashboard (10 Views)\nNginx 1.27 (:3000)"] -->|"/api/v1/* + HttpOnly Cookie / Bearer"| API["FastAPI + Uvicorn (UID 10001)\nRBAC + Redis Rate Limiter"]
    API <-->|"Atomic Lua Sliding Window + Lockout\nCelery Broker / Results"| Redis[("Redis 7")]
    API -->|"1-commit QUEUED + CALL_INGESTED\n(role: voiceguard_app)"| PG[("PostgreSQL 16 (Alembic 9a1e4c2d7b10)\nAppend-Only Audit Triggers")]
    Redis -->|"voiceguard_analysis queue"| Worker["Celery 5 Prefork Workers (UID 10001)"]
    Worker -->|"6 Detectors -> INV-001..008 -> Risk 0-100\nFindings + Escalations + SHA-256 Audit"| PG
```

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the complete component design and verified OpenAPI route catalog.

---

## 3. Technology Stack & Repository Structure

- **Backend**: Python 3.12 (Docker) / 3.14 (local verified), FastAPI, Pydantic v2, SQLAlchemy 2, Alembic (`4094b6f90a2a` -> `9a1e4c2d7b10`), PostgreSQL 16 (Docker) / SQLite WAL (local dev), Redis 7, Celery 5.
- **Frontend**: React 19, TypeScript 5.7, Vite 6, Tailwind CSS v4, Recharts, Lucide React, Nginx 1.27.
- **Testing & Benchmarking**: Pytest, HTTPX, Playwright, psutil.

```text
.
├── backend/
│   ├── alembic/versions/        # 4094b6f90a2a .. 9a1e4c2d7b10 (constraints, RBAC, audit triggers)
│   ├── app/
│   │   ├── api/v1/              # 10 API routers (/auth, /users, /calls, /violations, /reviews, /policies, /audit, /analytics, /reports, /system)
│   │   ├── core/                # config, rbac, security, distributed Redis rate_limit, logging
│   │   ├── database/            # session, migrations, roles (voiceguard_app), init_db
│   │   ├── engines/             # safety_engine (6 detectors + LLM/fallback), invariant_engine, risk_engine
│   │   ├── models/ & schemas/   # ORM models + strict Pydantic v2 contracts
│   │   ├── services/            # ingestion, analysis, review, policy, audit, analytics, reports
│   │   └── workers/             # Celery app & analyze_call_task
│   ├── requirements.txt         # Pinned Python dependencies
│   └── tests/                   # Unit, invariant, RBAC, PostgreSQL concurrency/immutability, Redis rate-limit tests
├── frontend/
│   ├── src/                     # 10-view React dashboard + role-aware navigation & API client
│   ├── tests/e2e.spec.ts        # Full-stack Playwright E2E suite
│   ├── Dockerfile & nginx.conf  # Multi-stage Vite build + hardened Nginx proxy (180s timeouts)
│   └── package-lock.json        # Pinned Node dependencies
├── benchmarks/                  # Legacy run_benchmarks.py + 4-category run_comprehensive_benchmarks.py + run_failure_recovery.py
├── benchmark_results/           # Measured JSON/CSV artifacts (engine, postgres, http, distributed, failure_recovery)
├── data/synthetic/generator.py  # Deterministic synthetic dataset generator (seed=42)
├── scripts/                     # run_sample_eval.py, run_e2e.py, test_live_llm.py
├── Dockerfile & docker-compose.yml
├── .env.example & .gitignore
└── SUBMISSION.md                # Competition submission brief (<= 800 words)
```

---

## 4. Setup & One-Command Execution

### Docker Compose (Production Stack: PostgreSQL 16 + Redis 7 + Celery 5 + FastAPI + Nginx)

```bash
cp .env.example .env
# Set strong unique values in .env for:
#   API_ACCESS_TOKEN, POSTGRES_PASSWORD, POSTGRES_APP_PASSWORD
docker compose up --build -d

# Wait/verify against running stack (100 calls -> completes in ~6-12s; audit_verified=True)
python scripts/run_sample_eval.py --base-url http://localhost:3000 --count 100
```

- **Dashboard**: `http://localhost:3000` | **Swagger API Docs**: `http://localhost:8000/docs` (`GET /health` unauthenticated).
- **Clean-Build Timing Note**: A cold `--no-cache` disposable stack build (`docker compose -p voiceguard_clean_eval build --no-cache && up -d --wait`) + 100-call `run_sample_eval.py` measured **`100.69s` (`<= 180s`)** end-to-end (`68.56s` build + `27.72s` migration/startup + `4.41s` sample evaluation).

### Local Development (Zero Docker / Zero Paid Key)

```bash
python -m venv .venv
.venv\Scripts\activate      # or: source .venv/bin/activate
pip install -r backend/requirements.txt
cd backend
# Copy .env.example -> .env; set AUTH_REQUIRED=false for zero-token local dev OR set API_ACCESS_TOKEN
python -m app.database.migrate
uvicorn app.main:app --host 127.0.0.1 --port 8000

# In a second terminal:
cd frontend && npm ci && npm run dev
```

---

## 5. Authentication, Roles & Permissions

- **Bootstrap Admin**: Signing in with `API_ACCESS_TOKEN` (`POST /api/v1/auth/session` or `Authorization: Bearer`) authenticates as initial `ADMIN` (`bootstrap-admin`). Create named accounts and scoped revocable API tokens (`POST /api/v1/users/{user_id}/tokens`) via **Users & Access**. Sessions issue expirable `HttpOnly; SameSite=Lax` cookies (`voiceguard_session`).

| Role | Access Scope |
|---|---|
| `ADMIN` | Full platform access (`18` permissions), including `users:manage`, `calls:ingest`, `calls:retry`, `policies:write`, `escalations:assign`. |
| `REVIEWER` | Read `analytics`, `calls`, `violations`, `policies`; review calls and resolve **unassigned or self-assigned** escalations only (`403` IDOR block otherwise). |
| `ANALYST` | Strictly read-only across `analytics`, `calls`, `violations`, `policies`, `system/performance`, and `reports` (`summary` & PII-masked CSV `export`). |
| `AUDITOR` | Strictly read-only across `audit/logs`, `audit/verify`, and `reports` (`summary` & PII-masked CSV `export`). |

---

## 6. Environment Configuration (`.env.example`)

| Variable | Default | Purpose |
|---|---|---|
| `ENVIRONMENT` | `development` | Set `production` to block SQLite fallback and enforce auth |
| `DATABASE_URL` | `backend/voiceguard.db` SQLite | PostgreSQL DSN (Docker/prod) or local SQLite path |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | `voiceguard` / *(set in `.env`)* | Schema-owner credentials used by `migrate` container |
| `POSTGRES_APP_USER` / `POSTGRES_APP_PASSWORD` | `voiceguard_app` / *(set in `.env`)* | Least-privilege runtime role (`backend`/`worker`) synced during `migrate` |
| `RUN_MIGRATIONS_ON_STARTUP` | `true` (dev) / `false` (Docker) | `false` in Docker where `migrate` owns Alembic upgrades |
| `CELERY_TASK_ALWAYS_EAGER` | `true` (dev) / `false` (Docker) | Dispatches to Redis/Celery workers when `false` |
| `AUTH_REQUIRED` / `API_ACCESS_TOKEN` | `true` / *(set in `.env`)* | Fail-closed authentication (`401` if unset/invalid) |
| `CORS_ORIGINS` | `http://localhost:5173,...` | Explicit origin allowlist (wildcard `*` rejected) |
| `RATE_LIMIT_BACKEND` | `auto` | `auto`, `redis` (Lua distributed across replicas), or `memory` |
| `TRUSTED_PROXY_CIDRS` | *(empty)* | Reverse-proxy CIDRs permitted to supply `X-Forwarded-For`/`X-Real-IP` |
| `RATE_LIMIT_FAIL_CLOSED_BUCKETS` | `users_admin,policy_write,audit_verify` | Buckets returning `503` if Redis is unreachable |
| `AUTH_FAILURE_THRESHOLD` / `AUTH_LOCKOUT_SECONDS` | `5` / `60` | Auth brute-force threshold & `429` lockout duration |
| `LLM_PROVIDER` / `LLM_API_KEY` | `fallback` / *(empty)* | Optional external LLM analyzer; fallback needs zero paid keys |

---

## 7. Tests & Benchmarks

```bash
# Backend regression suite (unit, invariants, RBAC, migrations, outage policies)
pytest backend/tests -v

# Live PostgreSQL 16 + Redis 7 integration suites inside Docker
docker compose exec -T -e ENVIRONMENT=test -e TEST_REDIS_URL=redis://redis:6379/2 backend python -m pytest tests/test_rate_limiting_distributed.py -v
docker compose exec -T -e ENVIRONMENT=test backend python -c "import os,pytest,sys; u=os.environ['POSTGRES_APP_USER']; p=os.environ['POSTGRES_APP_PASSWORD']; db=os.environ['POSTGRES_DB']; os.environ['TEST_POSTGRES_URL']=f'postgresql+psycopg://{u}:{p}@postgres:5432/{db}'; sys.exit(pytest.main(['tests/test_escalation_postgres_concurrency.py','tests/test_rbac_postgres.py','tests/test_audit_immutability_postgres.py','-v']))"

# Full-stack Playwright E2E against running Docker Compose
E2E_BASE_URL=http://localhost:3000 E2E_API_TOKEN=<your_token> npm --prefix frontend run test:e2e

# Clean 4-category benchmarks (outputs to benchmark_results/; legacy benchmarks/results/benchmark_latest.json preserved)
python benchmarks/run_comprehensive_benchmarks.py --suite engine
python benchmarks/run_comprehensive_benchmarks.py --suite postgres
python benchmarks/run_comprehensive_benchmarks.py --suite http --base-url http://localhost:3000
python benchmarks/run_comprehensive_benchmarks.py --suite distributed --base-url http://localhost:3000 --dist-counts 1000,5000,10000 --workers 1,2
python benchmarks/run_failure_recovery.py
```

---

## 8. Security Architecture & Known Limitations

- **Defense-in-Depth**: Non-root `uid=10001(voiceguard)` backend/worker containers (`cap_drop: ALL`, `no-new-privileges:true`), PBKDF2-HMAC-SHA256 (`210k` iterations) passwords, SHA-256 hashed API tokens, PostgreSQL `BEFORE UPDATE/DELETE/TRUNCATE` triggers on `audit_logs`, and runtime privilege separation (`voiceguard_app` cannot mutate `audit_logs`, `alembic_version`, or disable triggers).
- **Known Limitations**:
  1. **PostgreSQL Superuser / Table-Owner Boundary**: A PostgreSQL superuser (`voiceguard`) or table owner can disable triggers on the DB server; tamper-proof archival against malicious DBAs requires external WORM log streaming.
  2. **Audit-Chain Write Ceiling & VM RAM**: Linear `pg_advisory_xact_lock` + WAL fsync limits single-node throughput to `~20–36 calls/s`; scaling beyond 2 worker containers on this host approaches the `1.916 GiB` Docker Desktop VM RAM limit.
  3. **Live External LLM Mode**: Not verified (`LLM_PROVIDER=fallback` active without a live paid `LLM_API_KEY`).

Full evidence reports: [`SUBMISSION.md`](SUBMISSION.md), [`ARCHITECTURE.md`](ARCHITECTURE.md), [`BENCHMARK_RECONCILIATION_REPORT.md`](BENCHMARK_RECONCILIATION_REPORT.md), [`DISTRIBUTED_LOAD_TEST_REPORT.md`](DISTRIBUTED_LOAD_TEST_REPORT.md), [`POSTGRES_AUDIT_IMMUTABILITY_REPORT.md`](POSTGRES_AUDIT_IMMUTABILITY_REPORT.md), [`RATE_LIMITING_ABUSE_PROTECTION_REPORT.md`](RATE_LIMITING_ABUSE_PROTECTION_REPORT.md), [`RBAC_SECURITY_HARDENING_REPORT.md`](RBAC_SECURITY_HARDENING_REPORT.md), [`ESCALATION_CONCURRENCY_FIX_REPORT.md`](ESCALATION_CONCURRENCY_FIX_REPORT.md), and [`FINAL_COMPETITION_READINESS_REPORT.md`](FINAL_COMPETITION_READINESS_REPORT.md).
