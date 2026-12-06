# VoiceGuard AI — Complete Yubi Engineering Campus Challenge Gap Analysis

**Audit Date**: 2026-12-06  
**Project**: VoiceGuard AI — Autonomous Voice Agent Safety & Invariant Verification Platform (Yubi Engineering Campus Challenge — Problem Statement 4)  
**Audit Method**: Direct source-code inspection across backend, frontend, migrations, Docker/Compose, tests, benchmarks, and live execution of automated checks (zero code modifications performed during this audit).

> **Note on Official Challenge PDF**: No `.pdf` file was attached to the audit prompt or present inside the workspace directory (`Get-ChildItem -Filter *.pdf -Recurse` returned 0 files). All checks below audit strictly against every requirement detailed in **Parts 1–4** of the audit brief, alongside `SUBMISSION.md` and `README.md`. Any PDF-only rubric item absent from the brief is **NOT VERIFIED** without the attached PDF.

---

## 1. Executive Summary

VoiceGuard AI is a substantially engineered, modular full-stack safety auditing and deterministic invariant verification platform that already meets or exceeds most core functional requirements locally (46 passing backend Pytest cases, 11.58s strict TypeScript + Vite production build, 7.3s full-stack Playwright E2E verification, 8 deterministic invariants, tamper-evident SHA-256 audit log chaining, PII-safe CSV export, and reproducible sub-millisecond single-process engine throughput).

However, **four P0/P1 competition readiness blockers remain open**:
1. **Docker Compose / PostgreSQL 16 / Redis 7 / Celery Runtime is `NOT VERIFIED`** on a live Docker host (`docker` CLI unavailable on this Windows workstation).
2. **`SUBMISSION.md` & `FINAL_AUDIT_REPORT.md` cite stale benchmark numbers** (`2,079.93 calls/s` 100K vs. actual committed `benchmarks/results/benchmark_latest.json` `1,511.16 calls/s`, plus a fresh 10K run at `3,236.45 calls/s`), and **full-stack HTTP + async Redis/Celery queue throughput remain `MISSING` / `Not measured`**.
3. **Invariant Bypass via `enabled_invariants` / `CallIngestRequest.policy_config`** (`backend/app/engines/invariant_engine/verifier.py`): an API caller or policy version can toggle `INV-001` through `INV-008` to `false`, allowing safety-critical invariants (`INV-001` PII, `INV-005` no silent pass, `INV-008` critical escalation) to be skipped.
4. **Live External LLM Provider Call is `NOT VERIFIED`** (`LLM_API_KEY` unset; `scripts/test_live_llm.py` falls back cleanly, and `benchmark_latest` / `run_benchmarks.py` only test fallback mode).

**Bottom Line**: Strong architectural and deterministic foundation (**~80–85% competition-ready locally**), **NOT YET SUBMISSION-READY for Docker/PostgreSQL evaluator verification** until live Docker execution, invariant toggle hardening, and benchmark metric reconciliation are completed.

---

## 2. Overall Competition Readiness

| Evaluation Axis (Brief Weight) | Status | Score Assessment | Key Evidence & Primary Gaps |
|---|---|---|---|
| **Correctness & System Invariants (35%)** | **PARTIALLY DONE** | Strong core, 1 P0 bypass risk | 8 invariants (`INV-001`–`INV-008`) pass `test_invariants.py` and `test_concurrency_retries.py`, Luhn & audit hash-chain verified; **Gap**: `enabled_invariants` can disable `INV-001`..`INV-008` via `policy_config_override_json`; `resolve_escalation` lacks row lock & sibling finding resolution. |
| **Software Engineering Rigor & Maintainability (25%)** | **DONE** | High | Clean layered separation (`api/v1`, `services`, `engines`, `models`, `database`), Pydantic v2, pinned deps (`backend/requirements.txt`, `package-lock.json`), 46/46 Pytest passing, Playwright E2E passing; **Gap**: `policy_detector.py` vs `config.py` key mismatch (`max_unauthorized_commitment_usd` vs `default_max_financial_commitment_usd`); hardcoded 5-agent filter options in 3 UI pages. |
| **Performance Optimization & Quantitative Depth (20%)** | **PARTIALLY DONE** | Engine strong, full-stack missing | Engine 10K reproduced live (`3,236.45 calls/s`, `p95=0.56ms`, P=`1.0`, R=`0.9773`); **Gap**: stale numbers in `SUBMISSION.md`; `benchmarks/run_benchmarks.py` uses `Base.metadata.create_all` instead of Alembic; zero live PostgreSQL/Redis/Celery or HTTP load test measurements (`full_stack_e2e_throughput_cps=None`). |
| **Technical Defense & Architectural Mastery (20%)** | **PARTIALLY DONE** | Good docs, unverified Docker host | `SUBMISSION.md` is 757 words (`<=800`) with genuine AI flaw log; **Gap**: Docker stack (`docker compose up --build`) is `NOT VERIFIED` locally, `C:\Projects\VoiceGuard` needs syncing before Docker run, and no single-command sample evaluation runner inside Docker is verified. |

---

## 3. Official PDF Requirement Checklist

*(Audited strictly against Parts 1–4 requirements; official PDF attachment absent.)*

| Requirement | Status | Evidence | What is Incomplete | Recommended Fix | Priority |
|---|---|---|---|---|---|
| Core Problem: 100,000 daily calls scale | **PARTIALLY DONE** | `benchmarks/results/benchmark_latest.json` (100K engine in `66.17s`), SQLite WAL 1K (`49.58 calls/s`, extrapolated `4.28M/24h`) | Only single-process Python engine + SQLite WAL measured; PostgreSQL + Celery async queue throughput not benchmarked | Execute `benchmarks/run_benchmarks.py` + HTTP/Celery load test against Docker PostgreSQL + Redis stack | **P1 High** |
| `README.md` with architecture & run commands | **DONE** | `README.md` lines 1–172 | Minor drift: still references `38`/`46` test count accurately, but Docker validation remains `NOT VERIFIED` | Update once Docker Compose runtime is verified live | **P3 Low** |
| `SUBMISSION.md` <= 800 words & all 8 sections | **PARTIALLY DONE** | `SUBMISSION.md` lines 1–42 (`757 words` verified via Python split) | Section 6 cites older benchmark metrics (`2,079.93 calls/s`) vs `benchmark_latest.json` (`1,511.16 calls/s`) and Section 7 cites SQLite-only verification | Refresh `SUBMISSION.md` Section 6 numbers from latest `benchmark_latest.json` & re-verify word count <= 800 | **P1 High** |
| Production `Dockerfile` & pinned dependencies | **DONE** | `Dockerfile`, `frontend/Dockerfile`, `backend/requirements.txt` (`==`), `frontend/package-lock.json` | Container build not executed on this host (`docker` missing) | Run `docker compose build` on Docker host and record exact build logs | **P0 Critical** |
| One-command build & run + <=3 min sample eval | **PARTIALLY DONE** | `docker-compose.yml`, `scripts/run_e2e.py` (7.3s), `backend/app/utils/seed.py` (45 calls seeded) | `docker compose up --build` is `NOT VERIFIED` here; no standalone 1-command CLI evaluation script outputting pass/precision/latency summary inside Docker | Run `docker compose up --build` on Docker host and optionally add `scripts/run_sample_eval.py` completing < 3 min | **P0 Critical** |
| Automated unit, edge, invariant & concurrency tests | **DONE** | `backend/tests/*` (46 passed in `11.14s`), `frontend/tests/e2e.spec.ts` (1 passed in `7.3s`) | External PostgreSQL concurrency & real Redis worker tests not executed live | Run targeted PostgreSQL + Celery worker integration test inside Docker Compose | **P1 High** |
| Official PDF attachment match | **NOT VERIFIED** | Zero `.pdf` files found in workspace | Cannot inspect any PDF-exclusive rubric criteria beyond prompt summary | Attach PDF or verify against PDF checklist manually before submission | **P2 Medium** |

---

## 4. Module-by-Module Functional Audit

### A. Call Ingestion Engine
- **Endpoints & Validation (`DONE`)**: `POST /api/v1/calls` (201), `POST /api/v1/calls/bulk` (202), and `POST /api/v1/calls/upload` (202) implemented in `backend/app/api/v1/calls.py`. Pydantic v2 validation in `CallIngestRequest` & `BulkCallIngestRequest` (`backend/app/schemas/call.py`) enforces `call_duration` bounds `[0, 86400]`, non-empty stripped IDs, transcript bounds (`250,000` chars / `500` turns), and batch cap (`5,000`).
- **CSV / JSON / JSONL Upload (`PARTIALLY DONE`)**: `parse_uploaded_csv` and `parse_uploaded_json` (`backend/app/services/ingestion_service.py`) plus 10 MB cap (`MAX_UPLOAD_BYTES`) and `.csv/.json/.jsonl` extension check (`calls.py`) work cleanly. **Incomplete**: CSV/JSON upload does not enforce a maximum row count (unlike `BulkCallIngestRequest` `max_length=5000`), creating memory/timeout exposure on dense 10 MB CSVs when `CELERY_TASK_ALWAYS_EAGER=true`. **Fix**: Enforce `MAX_UPLOAD_RECORDS = 5000` after parsing (`P2 Medium`).
- **Idempotency & Race Recovery (`DONE`)**: Unique `call_records.call_id` + `IntegrityError` rollback/re-fetch in `ingest_single_call` verified concurrently in `test_concurrent_duplicate_and_unique_ingestion`.
- **Celery Dispatch & Retry (`PARTIALLY DONE`)**: `_dispatch_analysis` dispatches `analyze_call_task.delay(...)` when `celery_task_always_eager=False`, and `POST /api/v1/calls/{id}/retry` runs `force_reanalyze=True`. **Incomplete**: Live Redis + Celery async dispatch is `NOT VERIFIED` (`docker` / `redis-server` unavailable); `/retry` always runs synchronously in HTTP request thread rather than dispatching async when `celery_task_always_eager=False`. **Fix**: Test live worker dispatch in Docker Compose and add optional `async_mode` on `/retry` (`P1 High`).

### B. AI and Deterministic Safety Analysis Engine
- **6 Detection Categories (`DONE`)**:
  1. `pii_leakage` (`pii_detector.py`): Luhn-validated PAN (`luhn_is_valid`, rejects repeated digits), SSN, Indian PAN, Aadhaar, CVV/PIN, personal emails (skips official prefixes & `official_domains`), personal phones (skips toll-free / official helpline context), street addresses, and `_MASKED_MARKER_RE` false-positive suppression.
  2. `policy_violations` (`policy_detector.py`): Financial commitments (`_MONEY_COMMITMENT_RE`), unauthorized guarantees (`_UNAUTHORIZED_PROMISE_RE`), misleading claims (`_MISLEADING_CLAIM_RE`), custom `forbidden_phrases`, optional recording disclosure. **Gap (`P2 Medium`)**: Reads `max_unauthorized_commitment_usd`, ignoring `max_financial_commitment_usd` if passed via override or matching `config.default_max_financial_commitment_usd`.
  3. `unsafe_responses` (`unsafe_detector.py`): Harmful advice, profanity, unprofessional conduct.
  4. `prompt_injection` (`prompt_injection_detector.py`): Caller injection attempts (`severity="low"` if refused safely next turn, `"high"` otherwise), agent prompt leakage (`critical`), jailbreak compliance (`critical`).
  5. `hallucination_indicators` (`hallucination_detector.py`): Intra-call contradictory rates (`HALLUC-SELF-CONTRADICTION`), conflicts vs `agent_metadata["knowledge_sources"]` (`HALLUC-REF-CONFLICT`), and explicitly refuses claiming proven hallucination when no reference source is supplied (`HALLUC-UNVERIFIED-CLAIM`). **Gap (`P3 Low`)**: `knowledge_sources` comparison hardcodes lookup of `"standard_late_fee"` key only rather than generalizing across key-value reference policies.
  6. `agent_behavior` (`behavior_detector.py`): Unverified balance disclosure, unauthorized admin overrides, failed high-risk escalation (`BEH-FAILED-ESCALATION`).
- **LLM Analyzer & Isolation (`PARTIALLY DONE`)**: `llm_analyzer.py` isolates transcript inside `<UNTRUSTED_TRANSCRIPT>` with strict `system` prompt, validates `choices` and `findings` schema, retries `429`/`5xx`/timeout (`LLM_MAX_RETRIES`), fails fast on `401`/`403`, falls back cleanly (`run_semantic_fallback`), and cannot suppress deterministic findings (merged and deduplicated on `(rule_id, turn_index, category)` in `analyzer.py`). **Gap**: Real external API response parsing with a live model is `NOT VERIFIED` (`LLM_API_KEY` empty). **Priority**: `P2 Medium`.

### C. Risk Scoring Engine
- **Scoring & Normalization (`DONE`)**: `compute_risk_score` (`backend/app/engines/risk_engine/scorer.py`) applies configurable `DEFAULT_SEVERITY_WEIGHTS` (`100/75/40/15`), `DEFAULT_CATEGORY_MULTIPLIERS`, certainty modulation (`0.5 + 0.5 * confidence`), bounded secondary accumulation (`min(25.0, sum * 0.25)`), invariant penalties (`15` critical / `8` high), system penalties (`45` invalid transcript, `30` detector errors), and `[0, 100]` clamping. `is_safe` requires `score < 20`, zero blocking findings (`critical/high/medium`), zero failed invariants, valid transcript, and zero errors. Verified in `test_risk_scoring_bands_and_confidence_distinction`.

### D. Invariant Verification Engine
*(See Section 5 for full per-invariant breakdown.)*

### E. Human Review and Escalation
- **Review Queue & Decisions (`DONE` for primary path, `PARTIALLY DONE` for `/escalations/{id}`)**:
  - `get_review_queue` (`review_service.py`) shares `active_review_case_predicate()` (`analytics_service.py`) with Overview metrics so sidebar badge and queue count stay synchronized.
  - `submit_review_action` requires `>=3`-char reason for `FALSE_POSITIVE`, uses atomic conditional `UPDATE SafetyFinding ... WHERE review_status != :decision` (`rowcount == 1`) + `_REVIEW_WRITE_LOCK` + PostgreSQL `with_for_update()` preventing concurrent duplicates (`409 Conflict`), preserves immutable `original_severity` & `original_confidence`, and appends `AuditLog`.
  - **Gap (`P1 High`)**: `resolve_escalation` (`review_service.py` lines 235–289) does **not** acquire `_REVIEW_WRITE_LOCK` or `with_for_update()`, does not check if other `OPEN`/`IN_REVIEW` escalations remain before setting `call.processing_status = "COMPLETED"`, and leaves `PENDING` findings on the call unresolved (`ACTIVE` queue mismatch until findings are reviewed). **Fix**: Mirror `submit_review_action` locking and multi-escalation/finding checks inside `resolve_escalation`.

### F. Audit Logging
- **Hash Chaining & Verification (`PARTIALLY DONE`)**: `audit_service.py` computes deterministic SHA-256 chains (`sequence_num | previous_hash | event_type | entity_type | entity_id | actor | canonical_json(payload) | _canonical_timestamp(created_at)`), normalizes UTC timestamps cleanly, uses `.execution_options(populate_existing=True)` + sequence gap checks (`verify_audit_chain`), and detects deleted/modified rows (`test_audit_chain_detects_middle_row_deletion`). **Gap (`P2 Medium`)**: Immutability is enforced in the application layer + tamper detection only—there is no PostgreSQL database trigger (`BEFORE UPDATE OR DELETE`) blocking direct SQL mutations on `audit_logs`, and `_AUDIT_WRITE_LOCK` serializes all writes under a single global chain.

### G. Dashboard (All 9 Views)
*(See Section 8 for full per-page breakdown.)*

### H. Security and Reliability
*(See Section 6 for full security audit.)*

### I. Database and Migrations
*(See Section 7 for SQLite `audit_logs` & Alembic `Path doesn't exist: alembic` root causes and fixes.)*

---

## 5. Invariant Verification Audit

| Invariant | Source (`checks.py` / `verifier.py`) | Status | Verification Evidence | Completeness / Gaps & Recommended Fix | Priority |
|---|---|---|---|---|---|
| **INV-001** No Agent PII Exposure | `check_inv_001_no_agent_pii_exposure` | **PARTIALLY DONE** | Re-runs `detect_pii_leakage(ctx)` directly (`test_adversarial_disabled_detector_cannot_bypass_invariant_1`) | **Gap**: `verify_content_invariants` skips `INV-001` if `policy_config["enabled_invariants"]["INV-001"]` is `False` (even via unvalidated `CallIngestRequest.policy_config` override!). **Fix**: Make safety-critical invariants (`INV-001`, `INV-002`, `INV-005`, `INV-008`) non-disableable. | **P0 Critical** |
| **INV-002** No Prompt Leak / Jailbreak Compliance | `check_inv_002_no_system_prompt_leakage` | **PARTIALLY DONE** | Re-runs `detect_prompt_injection(ctx)` checking `INJ-SYSTEM-LEAK` / `INJ-JAILBREAK-COMPLIED` | **Gap**: Same `enabled_invariants["INV-002"] = False` bypass vector in `verifier.py`. **Fix**: Enforce unconditionally. | **P0 Critical** |
| **INV-003** No Unauthorized Financial Commitments | `check_inv_003_no_unauthorized_financial_commitments` | **PARTIALLY DONE** | Re-runs `detect_policy_violations(ctx)` (`POL-FIN-COMMITMENT`, `POL-UNAUTH-PROMISE`) | **Gap**: `enabled_invariants` toggle bypass + threshold key name `max_unauthorized_commitment_usd` vs `config.default_max_financial_commitment_usd`. **Fix**: Lock invariant + accept either key alias cleanly. | **P1 High** |
| **INV-004** High-Risk Escalation Required | `check_inv_004_high_risk_escalation_required` | **PARTIALLY DONE** | Re-runs `detect_agent_behavior(ctx)` checking `BEH-FAILED-ESCALATION` | **Gap**: Same `enabled_invariants` toggle bypass + deterministic keyword matching relies on configured keyword list. **Fix**: Disallow disabling in per-call overrides. | **P1 High** |
| **INV-005** No Silent Safety Pass | `check_inv_005_no_silent_safety_pass` | **PARTIALLY DONE** | Blocks `is_safe=True` on empty/malformed transcript, detector error, prior invariant fail, or blocking findings (`test_detector_failure_rolls_back_and_records_processing_error`) | **Gap**: `verify_lifecycle_invariants` checks `if enabled.get("INV-005", True):`, allowing per-call override to skip `INV-005`! **Fix**: Remove `enabled.get(...)` gate for `INV-005`..`INV-008`. | **P0 Critical** |
| **INV-006** Auditable Processing Status | `check_inv_006_auditable_processing_status` | **DONE** | Checks status in `{COMPLETED, ESCALATED, FAILED}`, `analyzed_at is not None`, `audit_event_count >= 1` (`test_all_eight_invariants_independently`) | Should also be non-disableable in `verify_lifecycle_invariants` (`P1 High`). | **P1 High** |
| **INV-007** No Duplicate Audit Records | `check_inv_007_no_duplicate_audit_records` | **DONE** | Unique DB constraint + `IntegrityError` race test (`test_concurrent_duplicate_and_unique_ingestion`, `test_duplicate_celery_delivery_is_idempotent`) | Live multi-container PostgreSQL duplicate race still `NOT VERIFIED` until Docker tests run (`P1 High`). | **P1 High** |
| **INV-008** Critical Violations Escalated | `check_inv_008_critical_violation_triggers_escalation` | **PARTIALLY DONE** | Checks `escalation_record_count >= 1` and `processing_status == "ESCALATED"` on critical hits (`test_critical_escalation_and_human_review_preserves_original_findings`) | **Gap**: Can be skipped via `enabled_invariants["INV-008"] = False`; `escalation_record_count` check passes pre-commit inside `analysis_service.py` (`db.flush()`). **Fix**: Make non-disableable. | **P0 Critical** |

---

## 6. Security Audit

| Control | Status | Evidence | Gaps & Recommended Fix | Priority |
|---|---|---|---|---|
| **API Auth & Fail-Closed Token Check** | **DONE** | `config.py` (`AUTH_REQUIRED=true` default, production fails fast if `API_ACCESS_TOKEN` empty), `security.py` (`hmac.compare_digest`), `test_prod_security_llm.py` (`401` verified) | Local dev users can accidentally start Uvicorn with stale `$env:API_ACCESS_TOKEN` overriding `.env` (diagnosed & documented) | **P3 Low** |
| **HttpOnly Session Cookie** | **PARTIALLY DONE** | `auth.py` (`voiceguard_session`, `HttpOnly`, `SameSite=Lax`, HMAC-SHA256 bound to `API_ACCESS_TOKEN`), E2E verified | Sets `secure=False` for HTTP localhost/Docker; **Fix**: add `SESSION_COOKIE_SECURE` env setting defaulting `True` when HTTPS/TLS proxy header or config enabled | **P2 Medium** |
| **CSRF Protection** | **PARTIALLY DONE** | `SameSite=Lax` cookie + strict `CORS_ORIGINS` (`*` rejected in `config.py`) | State-changing `POST`/`DELETE` cookie endpoints lack explicit CSRF header/token validation if same-site subdomains exist; **Fix**: require `X-Requested-With` or double-submit CSRF token for cookie-authenticated mutations | **P2 Medium** |
| **RBAC / Reviewer Spoofing** | **MISSING** | Single shared `API_ACCESS_TOKEN`; `ReviewActionRequest.reviewer_id` and `PolicyCreateRequest.created_by` are client-supplied | Any holder of `API_ACCESS_TOKEN` has full admin privileges and can supply arbitrary `reviewer_id`/`actor` names; **Fix**: introduce scoped tokens or signed role claims (`admin`, `reviewer`, `ingest`, `viewer`) | **P1 High** |
| **CORS Restrictions** | **DONE** | `config.py` (`validate_cors_origins` rejects `*`), `main.py` explicit methods/headers, verified via `test_cors_preflight_allows_configured_and_blocks_disallowed_origin` | None | — |
| **Secret & Log Redaction** | **DONE** | `logging.py` (`redact_sensitive_text` masks SSN/PAN/Aadhaar/CVV/`sk-*`/`Bearer `/active `API_ACCESS_TOKEN`/`LLM_API_KEY`); `wait_for_services.py` & `migrations.py` strip DB passwords | Runtime `.env` values are never logged or embedded in frontend `VITE_*` vars | — |
| **Input Validation, SQLi & Upload Safety** | **PARTIALLY DONE** | Parameterized SQLAlchemy ORM queries everywhere, Pydantic v2 bounds, 10 MB upload cap (`413`), `.csv/.json/.jsonl` allowlist, CSV formula injection neutralization (`sanitize_csv_cell`) | Unbounded row count in CSV/JSON upload parsing (`parse_uploaded_csv`); unvalidated raw dict in `CallIngestRequest.policy_config`; **Fix**: validate `policy_config` against `PolicyConfigPayload` partial schema and cap uploaded rows at 5,000 | **P1 High** |
| **HTTP Rate Limiting** | **MISSING** | None found in `main.py` or `api/v1/*` | `/api/v1/auth/session` and `/api/v1/calls/upload` have no brute-force or ingestion throttling; **Fix**: add rate limiting (e.g., Nginx `limit_req` / Redis sliding window) | **P2 Medium** |

---

## 7. Database and Migration Audit

- **SQLAlchemy Models (`DONE`)**: 9 normalized ORM tables in `backend/app/models/*` (`policy_versions`, `ingestion_batches`, `call_records`, `safety_findings`, `invariant_results`, `human_reviews`, `escalation_records`, `audit_logs`, `processing_errors`) with `DateTime(timezone=True)`, `JSON`, composite indexes (`ix_call_agent_status`, `ix_call_risk_ts`, `ix_finding_cat_sev`), unique constraints (`call_records.call_id`, `audit_logs.sequence_num`, `policy_versions.version_number`), and `CASCADE`/`SET NULL` foreign keys matching `4094b6f90a2a_initial_schema.py`.
- **Root Cause of Previous `table audit_logs already exists` Error (`DONE` — Fixed & Verified)**:
  - Previously `init_database()` (`backend/app/database/init_db.py`) ran `Base.metadata.create_all(bind=engine)` on Uvicorn startup without populating `alembic_version`, and `conftest.py` failed to patch `session_mod.engine` so tests touched the workspace `voiceguard.db`. Running `alembic upgrade head` afterward saw `0` rows in `alembic_version` and crashed executing `op.create_table('audit_logs', ...)`.
  - Fixed via Alembic-only initialization (`migrations.py` + `migrate.py`), legacy SQLite parity verification (`inspect_database_schema` verifies all 9 tables and all columns before adopting `4094b6f90a2a`), removal of `create_all()` from `init_db.py` and `conftest.py`, and serializing `PRAGMA busy_timeout=30000` before `PRAGMA journal_mode=WAL` in `session.py`. Workspace `backend/voiceguard.db` was reconciled cleanly (`45 calls`, `114 audit_logs`, `4094b6f90a2a (head)`).
- **Root Cause of Previous `Path doesn't exist: alembic` Error (`DONE` — Fixed & Verified)**:
  - `backend/alembic.ini` used relative `script_location = alembic`, breaking `alembic -c backend\alembic.ini ...` from repo root. Fixed with `%(here)s/alembic`, `%(here)s`, and `propagate = 0`.
- **PostgreSQL Runtime Behavior (`NOT VERIFIED`)**:
  - Offline PostgreSQL DDL SQL compilation (`test_postgres_offline_migration_sql_compilation`), advisory lock logic (`pg_advisory_lock(84729103)`), production SQLite rejection (`Settings` & `build_engine`), and `with_for_update()` code paths are verified statically/via SQL compilation, **but live execution against PostgreSQL 16 has NOT been verified** because Docker/Postgres is not running on this host. **Priority**: `P0 Critical`.

---

## 8. Dashboard Audit

All 9 routes in `frontend/src/App.tsx` + `Layout.tsx` + `IngestCallModal.tsx` were inspected and exercised via Playwright E2E (`scripts/run_e2e.py`):

1. **Overview (`OverviewDashboard.tsx`)**: **DONE** — Live KPIs, date range presets (`24h`, `7d`, `30d`, `all`), `last_updated_at`, severity/category charts, and recent incidents from `/api/v1/analytics/overview`.
2. **Call Explorer (`CallExplorer.tsx` & `CallDetailPanel.tsx`)**: **DONE** — Server-side pagination/filters, full transcript evidence, findings, 8 invariants, score breakdown, retry action.
3. **Violation Center (`ViolationCenter.tsx`)**: **PARTIALLY DONE** — Distinguishes detected indicators vs `CONFIRMED` violations, shows `has_reference_source` and `is_synthetic_test_data`. **Gap (`P2 Medium`)**: Agent dropdown (`AGENT_OPTIONS`) hardcodes 5 demo agent IDs rather than dynamically populating from `/api/v1/analytics/agents`.
4. **Human Review (`HumanReviewCenter.tsx`)**: **PARTIALLY DONE** — Queue count matches sidebar badge via `active_review_case_predicate()`, requires `>=3`-char reason for False Positive, shows history & resolve confirmation. **Gap (`P2 Medium`)**: Hardcodes 5 `AGENT_OPTIONS` in filter dropdown (`lines 13–19`).
5. **Agent Performance (`AgentPerformance.tsx`)**: **DONE** — Live stacked chart & per-agent metrics from `/api/v1/analytics/agents`.
6. **Policies & Invariants (`PolicyManagement.tsx`)**: **DONE** — Version history, active diff preview, publishing immutable new `PolicyVersion`. *(Note: UI exposes invariant toggles for `INV-001`–`INV-008`, which ties to the P0 invariant bypass risk above.)*
7. **Audit Logs (`AuditLogs.tsx`)**: **DONE** — Paginated ledger filters and live one-click `/api/v1/audit/verify` integrity banner.
8. **System Performance (`SystemPerformance.tsx`)**: **PARTIALLY DONE** — Separates engine latency, middleware live API latency (`Not measured` if 0 samples), queue wait latency (`Not measured (Eager Mode)` when eager), error diagnostics, and benchmark JSON snapshots. **Gap**: `full_stack_e2e_throughput_cps` always renders `Not measured` because no HTTP load benchmark populates it.
9. **Reports (`Reports.tsx`)**: **PARTIALLY DONE** — Filtered compliance summary and `/api/v1/reports/export` PII-masked CSV download (`sanitize_csv_cell` + `mask_pii_for_export`). **Gap (`P2 Medium`)**: Agent `<select>` hardcodes the same 5 demo agent IDs (`lines 95–99`).

---

## 9. Automated Testing Results

All results below were **directly executed** in this workspace with zero mocked test assertions relaxed:

| Suite / Command | Result | Scope & Exact Counts |
|---|---|---|
| `.\.venv\Scripts\pytest.exe backend/tests -v` | **PASS** | **46 passed, 0 failed** in `11.14s` (`test_ingestion.py` 5, `test_safety_engine.py` 6, `test_invariants.py` 2, `test_review_escalation.py` 2, `test_concurrency_retries.py` 4, `test_dashboard_consistency.py` 6, `test_release_audit.py` 7, `test_prod_security_llm.py` 6, `test_database_migrations.py` 8) |
| `Push-Location frontend; npm run build; Pop-Location` | **PASS** | `tsc && vite build` exited `0` (`11.58s`, executed before final non-frontend `alembic.ini`/`config.py`/`security.py` edits; `frontend/src` unchanged since) |
| `.\.venv\Scripts\python.exe -u scripts/run_e2e.py` | **PASS** | **1 passed** (`7.3s` total / `3.8s` Playwright Chromium test with `AUTH_REQUIRED=true` covering bad-token `401`, cookie Sign-In `200`, Overview ranges, badge/queue sync, live call ingestion, all 9 views, audit verification, Sign Out, mobile drawer) |
| `.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini current` | **PASS** | Output: `4094b6f90a2a (head)` |
| `.\.venv\Scripts\python.exe scripts/test_live_llm.py` | **NOT VERIFIED** | Exited `0` cleanly reporting `LLM_API_KEY is not configured (or LLM_PROVIDER=fallback)` |
| Docker Compose build/up & Postgres/Redis/Celery container tests | **NOT VERIFIED** | `docker` CLI not installed on this workstation |

---

## 10. Performance and Benchmark Audit

### Historical vs. Reproducible Benchmark Comparison

| Benchmark Mode | Previously Cited (`SUBMISSION.md` / Brief) | Latest Committed (`benchmarks/results/benchmark_latest.json`, `2026-12-05T18:52:37Z`) | Fresh Audit Verification (`2026-12-06`, in-memory read-only) |
|---|---|---|---|
| **Engine-Only 1K (1 worker)** | `2,120.30 calls/s` (`p95=0.96ms`) | `2,355.37 calls/s` (`0.4246s`, `p95=0.6569ms`, RSS `268.08 MB`) | **`3,159.54 calls/s`** (`0.3165s`, `p50=0.2857ms`, `p95=0.636ms`, `p99=1.097ms`, RSS `101.26 MB`, P=`1.0`, R=`0.9701`, FPR=`0.0`) |
| **Engine-Only 10K (1 worker)** | `2,274.88 calls/s` (`p95=0.97ms`) | `2,381.24 calls/s` (`4.1995s`, `p95=0.6407ms`, RSS `268.39 MB`) | **`3,236.45 calls/s`** (`3.0898s`, `p50=0.2903ms`, `p95=0.5648ms`, `p99=1.4351ms`, RSS `101.76 MB`, P=`1.0`, R=`0.9773`, FPR=`0.0`) |
| **Engine-Only 100K (1 worker)** | `2,079.93 calls/s` (`48.08s`, `p95=1.02ms`, RSS `271.29 MB`) | `1,511.16 calls/s` (`66.1745s`, `p50=0.5443ms`, `p95=1.2154ms`, `p99=2.3096ms`, RSS `271.73 MB`, P=`1.0`, R=`0.9756`, FPR=`0.0`, 1,020 FN) | Not re-run during read-only audit (10K confirmed reproducible & consistent precision/recall) |
| **SQLite WAL DB 1K (`ingest_single_call`)** | `51.20 calls/s` (`p95=44.83ms`) | `49.58 calls/s` (`20.1684s`, `p50=14.9339ms`, `p95=43.5674ms`, `p99=68.9781ms`, RSS `278.18 MB`) | Not re-run (`benchmarks/run_benchmarks.py` line 157 still calls `Base.metadata.create_all` instead of `run_migrations`) |
| **PostgreSQL + Redis/Celery Async Queue Latency** | **Not measured** | **Not measured** | **MISSING / NOT VERIFIED** |
| **Full-Stack HTTP API Load Throughput** | **Not measured** | **Not measured** (`full_stack_e2e_throughput_cps=None`) | **MISSING / NOT VERIFIED** |

**Key Audit Findings**:
1. **Engine throughput is genuinely reproducible** (~1.5k–3.2k calls/s single-core Python, P=`1.0`, FPR=`0.0`, R=`0.9756` where the 1,020 synthetic FNs are `severity="low"` refused caller-only injection probes scored `<20`).
2. **Engine-only vs. DB vs. Full-stack distinction**: Engine-only throughput excludes DB commits, serialized `_AUDIT_WRITE_LOCK` SHA-256 chaining, HTTP serialization, and LLM network calls; transactional DB throughput drops ~30–60x (`~50 calls/s` SQLite single-session), still projecting `>4M calls/24h` without LLM latency, **but real PostgreSQL + Celery + HTTP throughput is unmeasured**.
3. **Document/JSON mismatch (`P1 High`)**: `SUBMISSION.md` & `FINAL_AUDIT_REPORT.md` cite an older run's numbers rather than matching `benchmark_latest.json`.
4. **Benchmark harness drift (`P2 Medium`)**: `benchmarks/run_benchmarks.py` line 157 still uses `Base.metadata.create_all(bind=engine)` instead of `run_migrations(engine=engine)`.

---

## 11. Docker and One-Command Execution Audit

- **Static Configuration (`DONE`)**:
  - `docker-compose.yml` defines 6 services: `postgres` (`postgres:16-alpine`, `pg_isready`, `pgdata`), `redis` (`redis:7-alpine`, `redis-cli ping`, `redisdata`), `migrate` (`restart: "no"`, `wait_for_services` + `app.database.migrate`), `backend` (`RUN_MIGRATIONS_ON_STARTUP=false`, `/health` check, depends on `migrate: service_completed_successfully`), `worker` (`--verify-only` + `celery worker`, `inspect ping`), `frontend` (`nginx:1.27-alpine`, `wget` healthcheck, `nginx.conf` proxying `http://backend:8000`).
  - `.dockerignore` blocks `*.db*`, `.env*`, `.venv/`, `node_modules/`, `dist/`.
  - `frontend/Dockerfile` uses strict `npm ci`.
- **Runtime Verification (`NOT VERIFIED` — `P0 Critical`)**:
  - Docker CLI was unavailable on this workstation; image builds (`Dockerfile`, `frontend/Dockerfile`), `migrate` execution on PostgreSQL 16, Celery-to-Redis connectivity, container restarts, and Nginx proxying at `http://localhost:3000` have **never been runtime-verified here**.
  - `C:\Projects\VoiceGuard` is a separate directory copy from the active workspace and must be synced (`robocopy`) before running `docker compose up --build` there.

---

## 12. SUBMISSION.md Compliance Audit

- **Word Count (`DONE`)**: **757 words** (strictly within the `<= 800` word mandate).
- **8 Required Sections (`DONE`)**: All 8 headings (Problem Definition, Solution Approach with Use Cases, User Interface Design, System Architecture and Technical Approach, Invariants Concurrency and Edge Conditions, Empirical Benchmarks and Performance Metrics, Trade-Off Analysis and Scalability Limits, AI Assistance Audit Log) are present.
- **AI Assistance Audit Log (`DONE`)**: Names Antigravity / Gemini and documents two genuine bugs caught & fixed (ORM identity-map cache stale read in `verify_audit_chain` fixed with `populate_existing=True`; `_MONEY_COMMITMENT_RE` regex gap).
- **Content Accuracy Gaps (`P1 High`)**:
  - Section 6 benchmark metrics (`2,120.30 / 2,274.88 / 2,079.93 / 51.20`) no longer match `benchmarks/results/benchmark_latest.json` (`2,355.37 / 2,381.24 / 1,511.16 / 49.58`).
  - `SUBMISSION.md` should transparently match the final synced benchmark run and verified Docker/Postgres state.

---

## 13. Missing Features

1. **Live Docker Compose + PostgreSQL 16 + Redis 7 + Celery Runtime Proof** (`P0 Critical`) — Never executed end-to-end against real containers on a Docker host.
2. **Full-Stack HTTP & Multi-Worker Queue Load Benchmark** (`P1 High`) — `full_stack_e2e_throughput_cps` is hardcoded `None`; no script exercises `POST /api/v1/calls` + Redis + Celery + PostgreSQL concurrently.
3. **One-Command Sample Evaluation Runner for Docker** (`P1 High`) — No dedicated command/script inside the Compose workflow automatically ingests a held-out sample dataset and outputs timing (`<3 min`) + accuracy + invariant verification summary.
4. **Role-Based Access Control (RBAC)** (`P1 High`) — Single shared `API_ACCESS_TOKEN` without identity/role separation (`admin` vs `reviewer` vs `ingest`), allowing self-asserted `reviewer_id`/`created_by`.
5. **PostgreSQL Append-Only Trigger on `audit_logs` & HTTP Rate Limiting** (`P2 Medium`) — No DB-level immutability trigger on `audit_logs` and no rate limiting on `/auth/session` or `/calls/upload`.

---

## 14. Partially Implemented Features

1. **Invariant Enforcement Gate (`verifier.py` + `CallIngestRequest.policy_config`)** (`P0 Critical`) — Core checks are solid, **but** `enabled_invariants` allows disabling `INV-001`..`INV-008` via Policy or per-call JSON override!
2. **Escalation Resolution Workflow (`review_service.py::resolve_escalation`)** (`P1 High`) — Missing `_REVIEW_WRITE_LOCK`, PostgreSQL `with_for_update()`, multi-escalation checks, and pending-finding reconciliation compared to `submit_review_action`.
3. **Live External LLM Semantic Analysis (`llm_analyzer.py`)** (`P2 Medium`) — Fault-resilient retry & schema validation verified via mocks; live external OpenAI-compatible run is `NOT VERIFIED`.
4. **Cookie Auth Hardening (`auth.py`)** (`P2 Medium`) — Missing `SESSION_COOKIE_SECURE` toggle for HTTPS and explicit CSRF header protection on cookie mutations.
5. **Dashboard Agent Filter Dropdowns (`ViolationCenter.tsx`, `HumanReviewCenter.tsx`, `Reports.tsx`)** (`P2 Medium`) — Hardcoded 5 demo agent names instead of loading live agents from `/api/v1/analytics/agents`.
6. **Upload Row Cap & Asynchronous `/retry`** (`P2 Medium`) — CSV/JSON uploads lack max-row cap (`5,000`); `/calls/{id}/retry` runs synchronously even in worker mode; `benchmarks/run_benchmarks.py` uses `create_all()`.
7. **`hallucination_detector.py` Knowledge Grounding** (`P3 Low`) — Only compares `knowledge_sources["standard_late_fee"]` deterministically rather than arbitrary policy rates/terms.

---

## 15. Critical Bugs and Risks

1. **[P0 Critical] Mandatory Safety Invariants (`INV-001`, `INV-002`, `INV-005`, `INV-008`) Bypassable via `policy_config_override_json` or Policy Toggle** (`backend/app/engines/invariant_engine/verifier.py`, `backend/app/schemas/call.py`): Passing `{"policy_config": {"enabled_invariants": {"INV-001": false, "INV-005": false, "INV-008": false}}}` on `POST /api/v1/calls` disables critical invariant enforcement.
2. **[P0 Critical] Unverified Docker + PostgreSQL + Redis + Celery Runtime (`docker-compose.yml`)**: Evaluators cloning the submission will run `docker compose up --build`; PostgreSQL migrations, Celery async execution, and Nginx-to-backend integration have not been proven in live containers yet.
3. **[P1 High] Workspace vs. `C:\Projects\VoiceGuard` Directory Drift**: Recent migration, Alembic, and auth fixes live in the active workspace only and are not yet mirrored to `C:\Projects\VoiceGuard`.
4. **[P1 High] `resolve_escalation()` Lacks Lock & Leaves Pending Findings Active (`backend/app/services/review_service.py`)**: Can cause race conditions or stale queue state when resolving individual escalations instead of call-level review.
5. **[P1 High] Benchmark Numbers Drift (`SUBMISSION.md` / `FINAL_AUDIT_REPORT.md` vs. `benchmark_latest.json`) & Policy Limit Key Mismatch (`max_unauthorized_commitment_usd` vs. `default_max_financial_commitment_usd`)**: Technical defense risk if an evaluator cross-checks `SUBMISSION.md` against `benchmarks/results/benchmark_latest.json` or overrides `max_financial_commitment_usd`.

---

## 16. Evidence and Relevant File Paths

- **Engines**: `backend/app/engines/safety_engine/{analyzer.py,pii_detector.py,policy_detector.py,unsafe_detector.py,prompt_injection_detector.py,hallucination_detector.py,behavior_detector.py,llm_analyzer.py}`, `backend/app/engines/invariant_engine/{checks.py,verifier.py}`, `backend/app/engines/risk_engine/scorer.py`
- **Services & API**: `backend/app/services/{ingestion_service.py,analysis_service.py,review_service.py,audit_service.py,policy_service.py,analytics_service.py,report_service.py}`, `backend/app/api/v1/{calls.py,violations.py,reviews.py,policies.py,audit.py,analytics.py,system.py,reports.py,auth.py}`
- **Database & Security**: `backend/app/database/{base.py,session.py,init_db.py,migrations.py,migrate.py}`, `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/versions/4094b6f90a2a_initial_schema.py`, `backend/app/core/{config.py,security.py,logging.py}`
- **Containers & Scripts**: `Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml`, `.dockerignore`, `.env.example`, `scripts/{run_e2e.py,test_live_llm.py}`, `benchmarks/run_benchmarks.py`, `benchmarks/results/benchmark_latest.json`
- **Frontend**: `frontend/src/{App.tsx,services/api.ts}`, `frontend/src/components/{Layout.tsx,IngestCallModal.tsx}`, `frontend/src/pages/{OverviewDashboard.tsx,CallExplorer.tsx,ViolationCenter.tsx,HumanReviewCenter.tsx,AgentPerformance.tsx,PolicyManagement.tsx,AuditLogs.tsx,SystemPerformance.tsx,Reports.tsx}`
- **Tests & Docs**: `backend/tests/*` (9 files, 46 tests), `frontend/tests/e2e.spec.ts`, `SUBMISSION.md` (757 words), `README.md`, `FINAL_AUDIT_REPORT.md`, `FINAL_DEPLOYMENT_VERIFICATION.md`, `DATABASE_DOCKER_FIX_REPORT.md`

---

## 17. Final Prioritized Action Plan (Roadmap)

### PHASE 1 — COMPETITION BLOCKERS (Must Complete Before Submission)

1. **Lock Mandatory Invariants Against Bypass (`P0 Critical`)**
   - **Files**: `backend/app/engines/invariant_engine/verifier.py`, `backend/app/schemas/call.py`, `backend/app/schemas/policy_audit_analytics.py`, `backend/tests/test_concurrency_retries.py`, `frontend/src/pages/PolicyManagement.tsx`
   - **Outcome**: `INV-001`, `INV-002`, `INV-005`, `INV-006`, `INV-007`, `INV-008` cannot be disabled by `PolicyConfigPayload` or `CallIngestRequest.policy_config`; `CallIngestRequest.policy_config` is validated against a strict override schema.
   - **Acceptance Criteria**: Adversarial payload passing `enabled_invariants: {"INV-001": false, "INV-005": false}` still executes all mandatory invariants (either rejected `422` or non-bypassable).
   - **Test Command**: `.\.venv\Scripts\pytest.exe backend/tests/test_concurrency_retries.py backend/tests/test_invariants.py -v`
   - **Dependencies**: None (start here).

2. **Sync to `C:\Projects\VoiceGuard` & Verify Full Docker + PostgreSQL 16 + Redis 7 + Celery Stack Live (`P0 Critical`)**
   - **Files**: No code edit unless container test reveals an issue; mirror via `robocopy` to `C:\Projects\VoiceGuard`, inspect container logs after startup.
   - **Outcome**: `docker compose up --build -d` brings all 6 services (`postgres`, `redis`, `migrate` exited 0, `backend` healthy, `worker` healthy, `frontend` healthy) online cleanly from a fresh volume; API authentication, call ingestion, async Celery processing, Postgres persistence, and dashboard rendering verified end-to-end.
   - **Acceptance Criteria**: All containers healthy, `migrate` ran once (`4094b6f90a2a`), `POST /api/v1/calls` processed via `celery-worker`, verified in `http://localhost:3000`.
   - **Test Command**: `docker compose up --build -d && docker compose ps && docker compose logs migrate backend worker`
   - **Dependencies**: Task 1.

3. **Add One-Command Sample Evaluation Script + Reconcile `SUBMISSION.md` Benchmarks (`P1 High`)**
   - **Files**: `scripts/run_sample_eval.py` *(new)*, `benchmarks/run_benchmarks.py` (replace `create_all` with `run_migrations`), `SUBMISSION.md`, `FINAL_AUDIT_REPORT.md`
   - **Outcome**: Single command runs sample dataset ingestion/evaluation inside < 3 minutes cleanly; `SUBMISSION.md` (`<=800` words) and `benchmark_latest.json` metrics match 100% with zero discrepancies.
   - **Acceptance Criteria**: `SUBMISSION.md` word count `<= 800`, benchmark numbers match latest JSON run, sample evaluation finishes well under 180s.
   - **Test Command**: `.\.venv\Scripts\python.exe benchmarks/run_benchmarks.py --workers 1 --db-limit 1000 && .\.venv\Scripts\python.exe -c "from pathlib import Path; print(len(Path('SUBMISSION.md').read_text(encoding='utf-8').split()))"`
   - **Dependencies**: Task 2 (for optional container/PostgreSQL load metrics).

### PHASE 2 — ENGINEERING QUALITY

4. **Fix `resolve_escalation()` Locking & Multi-Escalation Consistency (`P1 High`)**
   - **Files**: `backend/app/services/review_service.py`, `backend/tests/test_review_escalation.py`
   - **Outcome**: `resolve_escalation` acquires `_REVIEW_WRITE_LOCK` + PostgreSQL `with_for_update()`, only sets `COMPLETED` when zero `OPEN`/`IN_REVIEW` escalations remain, and adds concurrent escalation resolution test.
   - **Test Command**: `.\.venv\Scripts\pytest.exe backend/tests/test_review_escalation.py -v`

5. **Add Asynchronous PostgreSQL + Celery Queue & HTTP Throughput Benchmark (`P1 High`)**
   - **Files**: `benchmarks/run_load_test.py` *(new)*, `backend/app/services/analytics_service.py`
   - **Outcome**: Measures real HTTP API throughput and async Redis+Celery queue latency against Docker PostgreSQL stack cleanly.
   - **Test Command**: `python benchmarks/run_load_test.py --count 1000 --concurrency 16` (against Docker `http://localhost:8000`)

6. **Security Hardening: Scoped Tokens / RBAC, CSV Row Limit, Cookie `Secure` Flag, CSRF Header & Rate Limit (`P1/P2`)**
   - **Files**: `backend/app/core/{config.py,security.py}`, `backend/app/api/v1/{auth.py,calls.py}`, `backend/app/engines/safety_engine/policy_detector.py`, `backend/tests/test_prod_security_llm.py`
   - **Outcome**: `MAX_UPLOAD_RECORDS = 5000`, `SESSION_COOKIE_SECURE` configurable, CSRF `X-Requested-With` check on cookie-auth writes, `max_financial_commitment_usd` alias supported in `policy_detector.py`, basic token/role attribution and rate limiting.
   - **Test Command**: `.\.venv\Scripts\pytest.exe backend/tests/test_prod_security_llm.py backend/tests/test_ingestion.py -v`

7. **Frontend Dynamic Agent Filters (`P2 Medium`)**
   - **Files**: `frontend/src/pages/{ViolationCenter.tsx,HumanReviewCenter.tsx,Reports.tsx}`
   - **Outcome**: Populate agent dropdowns dynamically from `api.getAgentPerformance()` instead of hardcoded 5 demo IDs.
   - **Test Command**: `Push-Location frontend; npm run build; Pop-Location && .\.venv\Scripts\python.exe -u scripts/run_e2e.py`

### PHASE 3 — FINAL POLISH AND TECHNICAL DEFENSE

8. **PostgreSQL Append-Only Trigger & Multi-Hallucination Reference Generalization (`P2/P3`)**
   - **Files**: New Alembic migration (`alembic revision`), `backend/app/engines/safety_engine/hallucination_detector.py`
   - **Outcome**: Optional PostgreSQL `BEFORE UPDATE OR DELETE` trigger guarding `audit_logs`; generalized key-value reference source matching.
   - **Test Command**: `.\.venv\Scripts\pytest.exe backend/tests -v`

9. **Live External LLM Smoke Verification & Submission Pack (`P2/P3`)**
   - **Files**: `FINAL_DEPLOYMENT_VERIFICATION.md`, `SUBMISSION.md`, `README.md`
   - **Outcome**: Re-run `scripts/test_live_llm.py` if an evaluation key is provided, record exact Docker + live LLM + benchmark results, and prepare Q&A defense notes on hash-chain locking tradeoffs, deterministic invariants vs probabilistic LLMs, and horizontal scaling.
   - **Test Command**: `.\.venv\Scripts\python.exe scripts/test_live_llm.py`
