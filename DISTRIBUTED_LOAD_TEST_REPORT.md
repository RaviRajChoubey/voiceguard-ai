# VoiceGuard AI — Distributed Load Test & Failure Recovery Report

**Execution Timestamp (UTC):** 2026-12-06  
**Target Stack:** Nginx 1.27 (`http://localhost:3000`) -> FastAPI + Uvicorn -> PostgreSQL 16 + Redis 7 -> Celery 5 (`voiceguard_analysis` queue, non-root UID `10001`)  
**Host / Docker Environment:** Windows 11 (`10.0.26300-SP0`), `12` logical CPUs, `15.68 GB` host RAM (`1.01–1.05 GB` free during final runs), Docker Desktop Linux VM **`CPUs=12`, `MemBytes=2057355264` (`1.916 GiB`)**.  
**Raw Artifacts:** [`benchmark_results/latest_distributed.json`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/benchmark_results/latest_distributed.json), [`benchmark_results/latest_distributed_summary.csv`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/benchmark_results/latest_distributed_summary.csv), [`benchmark_results/latest_failure_recovery.json`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/benchmark_results/latest_failure_recovery.json).

---

## 1. Distributed Scaling Matrix (32,000 Full-Stack Calls Executed)

Every run used 20 untimed warm-up calls, submitted 500-call batches via `POST /api/v1/calls/bulk` (`analyze_async=True`), awaited full Celery + PostgreSQL DB drain (`INGESTED`/`QUEUED`/`PROCESSING == 0`), verified SHA-256 audit chain continuity (`audit_verified`), and cleaned up only synthetic `BENCH-DIST-*` call rows while keeping `pgdata` intact.

| Worker Containers | Total Celery Procs | Calls Submitted | Analyzed in DB | Failed | Findings / Escalations | Ingest Elapsed (s) | Total Wall Elapsed (s) | Ingest Throughput (calls/s) | Completed Throughput (calls/s) | Worker Proc Latency p50 / p95 / p99 (ms) | Queue+Worker E2E p50 / p95 / p99 (ms) | Audit Verified |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| **1** | 4 | 1,000 | 1,000 | 0 | 950 / 388 | 33.25 | 36.01 | 30.07 | **27.77** | `14.82 / 19.52 / 21.76` | `44.16 / 61.81 / 71.23` | `True` (`62,805` events) |
| **1** | 4 | 5,000 | 5,000 | 0 | 5,107 / 2,039 | 163.95 | 167.07 | 30.50 | **29.93** | `13.99 / 19.50 / 22.68` | `42.28 / 62.83 / 74.88` | `True` (`74,906` events) |
| **1** | 4 | 10,000 | 10,000 | 0 | 10,311 / 4,103 | 331.68 | 334.73 | 30.15 | **29.88** | `14.18 / 20.04 / 23.95` | `42.56 / 64.25 / 80.54` | `True` |
| **2** | 8 | 1,000 | 1,000 | 0 | 950 / 388 | 27.60 | 29.70 | 36.24 | **33.67** (`+21.2%`) | `11.92 / 16.15 / 17.80` | `36.09 / 51.47 / 60.21` | `True` |
| **2** | 8 | 5,000 | 5,000 | 0 | 5,107 / 2,039 | 137.72 | 140.08 | 36.31 | **35.69** (`+19.2%`) | `11.89 / 15.78 / 18.20` | `35.78 / 51.00 / 59.65` | `True` |
| **2** | 8 | 10,000 | 10,000 | 0 | 10,311 / 4,103 | 295.59 | 298.86 | 33.83 | **33.46** (`+12.0%`) | `12.60 / 17.55 / 20.41` | `38.16 / 56.40 / 67.23` | `True` (`137,799` events) |

### Key Scaling & Resource Findings
1. **Zero Data Loss or Corruption Under Load:** Across all `32,000` full-stack calls (`2 x 16,000`), `failed_in_db == 0`, `rejected == 0`, finding/escalation counts were 100% deterministic across runs (`950/388`, `5,107/2,039`, `10,311/4,103`), and cryptographic audit-chain verification passed up to `137,799` events.
2. **Nginx 504 Incident Resolved:** An earlier pre-optimization `workers=2` 5,000-call run hit HTTP `504 Gateway Time-out` on batch #9 because 8 worker processes + 3 commits/call exceeded Nginx's default 60s timeout. Raising `proxy_read_timeout`/`proxy_send_timeout` to `180s` in [`frontend/nginx.conf`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/frontend/nginx.conf) and consolidating async ingestion to 1 atomic commit in [`ingestion_service.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/backend/app/services/ingestion_service.py) resolved the failure completely.
3. **Why Scaling Stopped at `workers=2` (`1.916 GiB` Docker VM Ceiling):** Pre-run `docker stats` at `workers=2` totaled `1,013.4 MiB` (`worker-1: 389.6 MiB`, `worker-2: 293.6 MiB`, `postgres: 175.3 MiB`, `backend: 109.8 MiB`, `redis: 31.64 MiB`, `frontend: 13.46 MiB`) out of `1.916 GiB` VM RAM. After `W2-10000`, `postgres` grew to `202.8 MiB` while `worker-1/2` RSS reclaimed/swapped to `236.4 / 170.8 MiB`, proving the `1.916 GiB` VM was near memory pressure. Scaling to `4` workers (~`1.37 GiB` Celery baseline + `~360 MiB` core services + page cache) would push past `1.916 GiB` without increasing throughput due to the `pg_advisory_xact_lock` bottleneck.

---

## 2. Controlled Failure & Recovery Verification

Executed via [`benchmarks/run_failure_recovery.py`](file:///c:/Users/Ravi%20Raj%20Choubey/OneDrive/Desktop/CSS_CHAPTER2/project/AI%20Voice%20Agent%20Safety%20&%20Invariant%20Verification/benchmarks/run_failure_recovery.py) (`exit 0`) against running Docker Compose containers:

| Scenario | Fault Injected | Recovery Timing | Data & Invariant Outcome | Audit Verified | Status |
|---|---|---|---|---|---|
| **Worker Restart Mid-Workload** | Submitted 200 bulk calls (`analyze_async=True`), restarted `worker` after `0.15s` | Worker healthy in `28.258s` | `accepted: 200`, `analyzed_in_db: 200`, `failed_in_db: 0`, `pending_after_wait: 0` | `True` | **RECOVERED** |
| **Redis Restart Between Workloads** | Restarted `redis` broker, waited healthy + 5s reconnect beat, submitted 100 calls | Redis healthy in `5.208s` | `accepted: 100`, `analyzed_in_db: 100`, `failed_in_db: 0` | `True` | **RECOVERED** |
| **Backend Restart & Idempotent Replay** | Submitted 50 calls, restarted `backend`, replayed same 50 calls + 50 new calls | Restart `7.721s`, `/health` ready `3.969s` | `replay_accepted: 0`, `replay_duplicates: 50`, `total_in_db: 100`, `analyzed_in_db: 100` | `True` | **RECOVERED** |

---

## 3. Post-Optimization Regression & Security Verification

- **Backend Test Suite (`.venv` pytest):** `89 passed, 5 skipped` (`tests/test_escalation_postgres_concurrency.py` & `tests/test_rbac_postgres.py` skipped only on local SQLite URL).
- **Live PostgreSQL 16 Concurrency & RBAC Suite (Docker `backend`):** **`5 passed` in `45.16s`** (`test_pg_concurrent_same_escalation_two_and_six_reviewers`, `test_pg_concurrent_different_escalations_both_succeed_without_deadlock`, `test_pg_concurrent_escalation_resolve_vs_finding_review_no_deadlock`, `test_pg_rollback_on_failure_preserves_consistency`, `test_pg_user_role_constraint_token_revocation_and_reviewer_idor`).
- **End-to-End Sample Evaluation (`scripts/run_sample_eval.py --base-url http://localhost:3000 --count 100`):** **`PASS`** (`database_dialect: postgresql`, `celery_eager_mode: False`, `duplicates: 100`, `failed: 0`, `calls_analyzed: 149`, `unsafe_calls: 71`, `open_escalations: 66`, `audit_verified: True` across `141,271` events, `total_elapsed_sec: 22.833`).
- **Container & Non-Root Health:** All 5 services (`postgres`, `redis`, `backend`, `worker`, `frontend`) `healthy` at Alembic head `8f4b2c1d9e03`; both `backend` and `worker` execute as `uid=10001(voiceguard)`.
