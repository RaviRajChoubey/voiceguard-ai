# VoiceGuard AI — Technical Submission
**Yubi Engineering Campus Challenge – Problem Statement 4**

## 1. Problem Definition
Autonomous voice agents handling 100,000+ daily financial and support interactions carry severe compliance risks: unmasked PII disclosures, prompt-injection instruction leaks, unauthorized financial commitments, fabricated claims, and unescalated high-risk incidents. Relying solely on probabilistic LLM judges introduces non-deterministic blind spots and weak auditability. VoiceGuard AI continuously audits conversations against deterministic safety invariants, computes explainable risk scores, escalates critical breaches, and enforces a cryptographically chained, database-immutable audit ledger.

## 2. Solution Approach with Use Case
VoiceGuard AI pairs a deterministic pipeline with an optional OpenAI-compatible semantic analyzer (defaulting to a zero-key deterministic fallback) across six detector categories (`pii_leakage`, `policy_violations`, `unsafe_responses`, `prompt_injection`, `hallucination_indicators`, `agent_behavior`):
- **PII Enforcement**: Luhn-verified payment cards, SSN/PAN/Aadhaar, CVV, email, phone, and address matching in agent speech, suppressing false positives on masked values and invalid card IDs.
- **Prompt Defense**: Flags jailbreaks, delimiter smuggling, and system-prompt leakage (`INV-002`).
- **Financial Guardrails**: Detects commitments above policy limits (`$500` default) and unauthorized waivers (`INV-003`).
- **Mandatory Escalation**: Verifies agent escalation on fraud, legal, or self-harm triggers (`INV-004`) and opens review cases (`INV-008`).

## 3. UI Design
Built with React 19, TypeScript, Vite, Tailwind CSS, and Recharts (`#080C14` / `#0F172A` palette, zero hardcoded metrics), exposing ten RBAC-guarded views: **Overview**, **Call Explorer**, **Violation Center**, **Human Review** (preserving original AI severity/confidence), **Agent Performance**, **Policies & Invariants**, **Audit Logs** (SHA-256 chain verification), **System Performance** (`p50`/`p95`/`p99` telemetry), **Reports** (PII-masked CSV export), and **Users & Access**.

## 4. System Architecture & Technical Approach
- **Runtime & Security**: Docker Compose orchestrates non-root (`uid=10001`) FastAPI/Uvicorn and Celery 5 workers (`voiceguard_analysis` queue), Nginx 1.27 (`180s` timeouts), PostgreSQL 16 (Alembic `9a1e4c2d7b10`), and Redis 7. RBAC (`ADMIN`, `REVIEWER`, `ANALYST`, `AUDITOR`) enforces deny-by-default permissions and session revocation.
- **Immutable Audit Ledger**: `audit_logs` chains SHA-256 digests (`sequence_num | previous_hash | payload | UTC timestamp`) via `pg_advisory_xact_lock(84729109)`. PostgreSQL triggers (`trg_audit_logs_no_update_delete`, `trg_audit_logs_no_truncate`) block `UPDATE`/`DELETE`/`TRUNCATE`, while runtime containers use non-owner role `voiceguard_app` (`SELECT, INSERT` only on `audit_logs`).
- **Distributed Rate Limiting**: Atomic Redis Lua sliding-window scripts (`TIME` + `ZSET` `PEXPIRE`) share limits and auth lockouts (`5` failures/`60s`) across replicas, key by SHA-256-hashed user/token/trusted-IP identities (`TRUSTED_PROXY_CIDRS` anti-spoofing), emit `RateLimit-*` headers, and fail closed (`503`) on `users_admin`, `policy_write`, and `audit_verify` during Redis outages.

## 5. Invariants, Concurrency & Edge Conditions
Mandatory invariants (`INV-001`, `INV-002`, `INV-005`, `INV-006`, `INV-007`, `INV-008`) execute unconditionally across global settings, `PolicyVersion` ORM listeners, and strict per-call overrides; bypass/tamper attempts fail closed (`422` or `FAILED`/`is_safe=False`) with `POLICY_*_REJECTED` audit events. Escalations serialize via PostgreSQL `SELECT ... FOR UPDATE` row locks (`CallRecord -> EscalationRecord -> SafetyFinding`), explicit transitions, and partial unique index `uq_human_reviews_escalation_resolved` (`409` on double resolution). Hallucination indicators never claim proof without a reference source.

## 6. Empirical Benchmarks & Performance Metrics
Reconciled via `benchmarks/run_comprehensive_benchmarks.py` (Windows 11, Python 3.14.5, Docker VM `1.916 GiB` RAM; legacy `benchmarks/results/benchmark_latest.json` preserved):
- **A. Engine-Only (`1K` / `10K` / `100K`, 100 warmup)**: `2,912.73`, `3,050.81`, and `2,513.66 calls/s` (`100K` in `39.78s`, `p50=0.35ms`, `p95=0.75ms`, `p99=1.62ms`, RSS `241.2 MB`, `P=1.0`, `R=0.9757`, `FPR=0.0`).
- **B. PostgreSQL Transactional (`1,000` calls, inline)**: `31.93 calls/s` (`p50=29.06ms` at `5,635` audit events) -> `20.14 calls/s` (`p50=47.03ms` at `141,246` events).
- **C. HTTP Ingestion (`http://localhost:3000`)**: Single REST `16.54–33.23 calls/s`; `1K` bulk `28.42–38.94 calls/s`.
- **D. Full-Stack Distributed Docker (`1K / 5K / 10K`, `32,000` calls, `0` failed, `audit_verified=True` at `137,799` events)**: `1` worker (`4` procs) completed `27.77`, `29.93`, and `29.88 calls/s` (`10K` in `334.73s`, `queue+worker p50=42.56ms`); `2` workers (`8` procs) completed `33.67`, `35.69`, and `33.46 calls/s` (`10K` in `298.86s`, `p50=38.16ms`, `+12–21%`).
- **Redis Overhead & Clean Reproducibility**: Lua rate check averaged `0.58ms` (`~221 bytes/key`). Clean `--no-cache` Docker build, migration, worker startup, and 100-call evaluation completed in `100.69s` (`<= 180s`; `audit_verified=True`). Worker/Redis/backend restart tests (`run_failure_recovery.py`) all `RECOVERED`.

## 7. Trade-Off Analysis & Scalability Limits
Global `pg_advisory_xact_lock` hash chaining and PostgreSQL WAL fsync limit single-node writes to `~20–36 calls/s` (sub-linear `+12–21%` worker scaling). Scaling 10x requires sharded per-tenant hash chains with periodic Merkle anchoring. Docker Desktop VM RAM (`1.916 GiB`) reached `1,013 MiB` at `2` workers with post-10K memory reclaim, capping scale at `2` workers locally. Deterministic fallback rules execute sub-millisecond; live external LLMs add 300–1500ms latency.

## 8. AI Assistance Audit Log
**Tools Used**: Antigravity AI coding assistant for architecture, hardening, load testing, and verification.
**Flaws Caught & Corrected**:
1. **Stale ORM Cache in `verify_audit_chain()`**: Read cached `AuditLog` ORM instances, missing direct SQL updates in tamper tests (`test_review_escalation.py`); fixed via `populate_existing=True` and optimized to tuple projection (`4.43s` across `141,326` events).
2. **Row-Lock Privilege Conflict under Least Privilege**: Using `SELECT ... FOR UPDATE` in `append_audit_event()` failed (`InsufficientPrivilege`) once runtime `voiceguard_app` lost `UPDATE` privilege on `audit_logs`; removed redundant lock because `pg_advisory_xact_lock` already serializes writers (`6/6` live PG role tests passed).
