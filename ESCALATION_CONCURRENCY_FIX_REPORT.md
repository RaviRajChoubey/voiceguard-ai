# VoiceGuard AI — Escalation Concurrency & Consistency Fix Report

**Date**: 2026-12-06  
**Scope**: Escalation resolution concurrency (`resolve_escalation()`), human-review synchronization (`submit_review_action()`), PostgreSQL row-level locking, database constraints & Alembic migration (`7c3a8d1b5e92`), API conflict/error determinism, and real PostgreSQL 16 concurrency verification.

---

## 1. Original Problems Discovered

Inspection of `backend/app/services/review_service.py`, `backend/app/api/v1/reviews.py`, `backend/app/models/review.py`, `backend/app/models/finding.py`, and `backend/app/services/audit_service.py` revealed six production concurrency and consistency defects:

1. **No Row-Level Locking in `resolve_escalation()`**: `resolve_escalation()` queried `EscalationRecord` and `CallRecord` without PostgreSQL `SELECT ... FOR UPDATE`, allowing concurrent reviewers to read the same `OPEN` snapshot simultaneously, overwrite each other's `assigned_to`/`resolution_notes`/`resolved_at` (lost update), and insert duplicate `HumanReview` and `ESCALATION_UPDATED` `AuditLog` entries.
2. **Invalid Lifecycle State Transitions Accepted**: `resolve_escalation()` only checked `if esc.status == req.action`, allowing backward transitions from terminal `RESOLVED` back to `IN_REVIEW` while leaving `resolved_at` populated.
3. **Escalation/Finding & Multi-Escalation Desynchronization**:
   - Resolving an escalation via `resolve_escalation(..., action="RESOLVED")` updated `CallRecord.processing_status` to `"COMPLETED"` without synchronizing `PENDING` `SafetyFinding` rows to `"CONFIRMED"`, leaving calls active in `active_review_case_predicate()` (`overview.pending_review_cases` / `pending_findings`).
   - Calls with multiple open escalations could prematurely transition `CallRecord.processing_status` to `"COMPLETED"` when only one escalation closed.
4. **Lock-Order & Audit-Lock Contention Risk**:
   - `submit_review_action()` locked `CallRecord` and optionally `SafetyFinding`, while querying `EscalationRecord` unlocked, creating divergent lock paths relative to `resolve_escalation()`.
   - `append_audit_event()` serialized via a Python `threading.Lock()` (single-process only) and `range(5)` retries over `SELECT ... ORDER BY sequence_num DESC LIMIT 1 FOR UPDATE`, risking cross-process races and retry exhaustion under high PostgreSQL concurrency.
5. **Missing Database Constraints & Composite Lookup Indexes**: No `CHECK` constraints restricted `escalation_records.status` or `safety_findings.review_status`; `human_reviews` lacked an `escalation_id` linkage or partial unique index preventing duplicate `RESOLVED` resolution records per escalation; composite `(call_record_id, status)` and `(call_record_id, review_status)` indexes were absent.
6. **Unhandled `SQLAlchemyError` & Whitespace Validation**: Blank whitespace `resolution_notes` passed Pydantic `min_length=1`, and database exceptions during escalation resolution lacked explicit `db.rollback()` + safe `500` API error mapping.

---

## 2. Root Causes

- **Non-atomic read-modify-write**: Status checks ran in Python on unlocked snapshots before `db.commit()`, rather than inside a row-locked PostgreSQL transaction with conditional update guards.
- **Unbound workflow state machine**: Lifecycle transitions were checked via inequality (`esc.status == req.action`) instead of an explicit transition table (`VALID_ESCALATION_TRANSITIONS`).
- **Incomplete schema enforcement**: Relied solely on application checks without database `CHECK` constraints or partial unique constraints on escalation resolution rows.
- **Missing cross-endpoint lock hierarchy**: `analyze_call_record()`, `submit_review_action()`, and `resolve_escalation()` lacked a unified lock acquisition order across `CallRecord`, `EscalationRecord`, `SafetyFinding`, and `AuditLog`.

---

## 3. Files Changed

- [`backend/app/models/review.py`](backend/app/models/review.py): Added nullable `HumanReview.escalation_id` FK (`escalation_records.id`, `ON DELETE SET NULL`), partial unique index `uq_human_reviews_escalation_resolved` (`decision = 'RESOLVED' AND escalation_id IS NOT NULL`), `ck_escalation_status_valid` `CheckConstraint`, and `ix_escalation_call_status` composite index.
- [`backend/app/models/finding.py`](backend/app/models/finding.py): Added `ck_finding_review_status_valid` `CheckConstraint` and `ix_finding_call_review_status` composite index.
- [`backend/alembic/versions/7c3a8d1b5e92_escalation_concurrency_constraints.py`](backend/alembic/versions/7c3a8d1b5e92_escalation_concurrency_constraints.py): Non-destructive, idempotent Alembic migration upgrading `4094b6f90a2a` -> `7c3a8d1b5e92` on PostgreSQL and SQLite (plus offline PostgreSQL SQL compilation support).
- [`backend/app/schemas/call.py`](backend/app/schemas/call.py): Added optional `escalation_id: Optional[str] = None` on `HumanReviewResponse`.
- [`backend/app/schemas/policy_audit_analytics.py`](backend/app/schemas/policy_audit_analytics.py): Added optional backward-compatible `finding_ids: Optional[List[str]] = None` on `EscalationResolveRequest` for targeted/partial finding resolution.
- [`backend/app/services/review_service.py`](backend/app/services/review_service.py): Implemented `InvalidEscalationTransitionError`, `VALID_ESCALATION_TRANSITIONS`, `_lock_call_workflow()`, atomic `resolve_escalation()`, hardened `submit_review_action()`, finding synchronization, partial resolution rules, and explicit rollback handling.
- [`backend/app/services/audit_service.py`](backend/app/services/audit_service.py): Added PostgreSQL transaction-scoped `pg_advisory_xact_lock(84729109)` and expanded `IntegrityError` retry budget to `16` attempts while reserving `_AUDIT_WRITE_LOCK` for SQLite.
- [`backend/app/api/v1/reviews.py`](backend/app/api/v1/reviews.py): Mapped `ReviewValidationError` -> HTTP `400`, `InvalidEscalationTransitionError` / `DuplicateReviewError` -> HTTP `409`, missing entity (`ValueError`) -> HTTP `404`, and `SQLAlchemyError` -> `db.rollback()` + safe HTTP `500`.
- [`backend/tests/test_database_migrations.py`](backend/tests/test_database_migrations.py): Updated head revision checks to `get_head_revision()` and asserted new PostgreSQL DDL constraints/indexes in offline compilation.
- [`backend/tests/test_escalation_hardening.py`](backend/tests/test_escalation_hardening.py): Added 7 regression tests covering lifecycle transitions, partial resolution, finding synchronization, DB constraints, rollback/retry, `404`/`400`/`409` responses, and SQLite contention smoke behavior.
- [`backend/tests/test_escalation_postgres_concurrency.py`](backend/tests/test_escalation_postgres_concurrency.py): Added 4 real PostgreSQL multi-session `threading.Barrier` concurrency & rollback tests.

---

## 4. Database and Transaction Strategy

- Every escalation and human-review mutation executes inside a single SQLAlchemy transaction bounded by `SessionLocal` (`autocommit=False`).
- Input validation (non-blank `reviewer_id`, `reviewer_name`, `resolution_notes`, and `finding_ids` vs `action`) executes **before** acquiring database locks.
- No external HTTP or LLM calls occur inside `resolve_escalation()` or `submit_review_action()`.
- Database constraints reinforce application checks:
  - `uq_human_reviews_escalation_resolved` (`UNIQUE (escalation_id) WHERE decision = 'RESOLVED' AND escalation_id IS NOT NULL`) guarantees at most one `RESOLVED` resolution record per escalation in both PostgreSQL and SQLite.
  - `ck_escalation_status_valid` enforces `status IN ('OPEN', 'IN_REVIEW', 'RESOLVED')`.
  - `ck_finding_review_status_valid` enforces `review_status IN ('PENDING', 'CONFIRMED', 'FALSE_POSITIVE')`.
- Any exception (`IntegrityError`, `SQLAlchemyError`, `ReviewValidationError`, conflict) calls `db.rollback()` so zero partial mutations commit.

---

## 5. Locking Strategy

- **Dialect-Aware Concurrency Control**:
  - On **PostgreSQL**, `resolve_escalation()` and `submit_review_action()` use **zero global Python mutex** (`nullcontext()`), relying directly on PostgreSQL `SELECT ... FOR UPDATE` row locks so unrelated escalations/calls proceed in parallel while same-call operations serialize at the database row level across threads and processes.
  - On **SQLite**, where `FOR UPDATE` is ignored, `_REVIEW_WRITE_LOCK` serializes in-process SQLite writes.
- **Canonical Lock Order (Deadlock Freedom)**:
  1. Unlocked lookup of `EscalationRecord.call_record_id` (read-only; returns `404` if absent).
  2. Lock parent `CallRecord` row (`WHERE id = :call_record_id FOR UPDATE`).
  3. Lock all `EscalationRecord` rows for `call_record_id` ordered by `EscalationRecord.id ASC` (`FOR UPDATE`), then re-read and re-validate the target `esc.status`.
  4. Lock all `SafetyFinding` rows for `call_record_id` ordered by `SafetyFinding.id ASC` (`FOR UPDATE`) when resolving findings.
  5. Conditional atomic `UPDATE escalation_records ... WHERE id = :id AND status = :prev_status` (`rowcount == 1`).
  6. Append `AuditLog` (`pg_advisory_xact_lock(84729109)` -> `SELECT ... ORDER BY sequence_num DESC LIMIT 1 FOR UPDATE`), immediately followed by `db.commit()`.
- Because every path (`analyze_call_record()`, `submit_review_action()`, `resolve_escalation()`) acquires locks in strictly non-decreasing hierarchy order (`CallRecord` -> ordered `EscalationRecord`s -> ordered `SafetyFinding`s -> `AuditLog`), circular lock waits cannot occur.

---

## 6. Escalation / Finding Consistency Rules

1. **Allowed Lifecycle Transitions (`VALID_ESCALATION_TRANSITIONS`)**:
   - `OPEN` -> `IN_REVIEW` or `RESOLVED`
   - `IN_REVIEW` -> `RESOLVED`
   - `RESOLVED` -> terminal (`set()`): repeated `RESOLVED` or backward `RESOLVED -> IN_REVIEW` raises HTTP `409 Conflict`.
2. **Finding Synchronization on `action == "RESOLVED"`**:
   - **Targeted / Partial Finding Resolution (`finding_ids` provided)**: Validates every requested finding ID belongs to `esc.call_record_id` (else `400 Bad Request`), then transitions only those `PENDING` findings to `CONFIRMED`.
   - **Full Call-Level Synchronization (`finding_ids is None` and no other `OPEN`/`IN_REVIEW` escalations remain on `call_record_id`)**: Transitions remaining `PENDING` findings on `call_record_id` to `CONFIRMED` and updates `CallRecord.processing_status` from `"ESCALATED"` to `"COMPLETED"`.
   - **Partial Escalation Closure (`remaining_active_escs > 0` without `finding_ids`)**: Marks only the targeted `EscalationRecord` `RESOLVED`, while keeping `CallRecord.processing_status == "ESCALATED"` and remaining `PENDING` findings open until the final active escalation closes.
3. **Preservation Guarantees**:
   - Already-reviewed findings (`CONFIRMED` or `FALSE_POSITIVE`) are never overwritten.
   - `SafetyFinding.original_severity` and `original_confidence` remain immutable.
   - Findings and escalations on unrelated `CallRecord` rows are never modified.

---

## 7. Idempotency and Audit Behavior

- Existing call-ingestion idempotency (`CallRecord.idempotency_key` + unique `call_id`) is unchanged.
- Existing escalation/review semantics return deterministic HTTP `409 Conflict` (`DuplicateReviewError` / `InvalidEscalationTransitionError`) for repeated or terminal-state resolution attempts rather than silently creating duplicate `HumanReview` or `AuditLog` entries.
- `AuditLog` events (`ESCALATION_UPDATED`) are emitted only after all row locks, state transition checks, conditional `UPDATE` guard (`rowcount == 1`), finding updates, and `HumanReview` insert succeed; failed or conflicting transactions roll back before committing `AuditLog`.
- SHA-256 hash chaining (`verify_audit_chain`) remained verified (`verified=True`) across all SQLite and PostgreSQL tests and live Docker runs.

---

## 8. PostgreSQL Concurrency Test Methodology

- File: [`backend/tests/test_escalation_postgres_concurrency.py`](backend/tests/test_escalation_postgres_concurrency.py)
- Executed directly inside the Docker Compose `backend` container against live **PostgreSQL 16.16** (`TEST_POSTGRES_URL="$DATABASE_URL"`), with `ENVIRONMENT=development` set solely for the ephemeral `pytest` subprocess so `conftest.py` test settings load cleanly without modifying the running `backend` or `worker` container environments.
- Used independent SQLAlchemy sessions (`SessionFactory()`) per worker thread inside `ThreadPoolExecutor` synchronized via `threading.Barrier` to force genuine simultaneous database transactions:
  - 2 reviewers resolving the same escalation simultaneously (`Barrier(2)`).
  - 6 concurrent requests resolving the same escalation simultaneously (`Barrier(6)`).
  - 4 concurrent reviewers resolving 4 different escalations simultaneously (`Barrier(4)`).
  - Concurrent `resolve_escalation()` vs `submit_review_action(..., decision="FALSE_POSITIVE", finding_id=...)` on the same call (`Barrier(2)`).
  - Injected `SQLAlchemyError` failure verifying full PostgreSQL transaction rollback and audit-chain integrity.

---

## 9. Before-and-After Test Results

- **Before Changes**:
  - `pytest backend/tests -q`: `76 passed in 12.73s` (SQLite only; zero PostgreSQL concurrency tests; `resolve_escalation()` lacked row locking, backward-transition blocking, finding synchronization, and DB uniqueness constraints).
- **After Changes**:
  - **SQLite / API / Migration / Invariant Suite (`.\.venv\Scripts\pytest.exe backend/tests -v`)**: **`83 passed, 4 skipped, 2 warnings in 37.30s`** (the 4 skipped tests are the PostgreSQL-only tests in `test_escalation_postgres_concurrency.py` skipped cleanly when `TEST_POSTGRES_URL` is unset).
  - **PostgreSQL 16 Concurrency Suite (Docker `backend` -> live `postgres:16-alpine` v16.16)**: **`4 passed, 2 warnings in 2.70s`**.
  - **Docker Compose Alembic Upgrade (`migrate-1`)**: Upgraded existing `pgdata` PostgreSQL 16 volume cleanly (`4094b6f90a2a -> 7c3a8d1b5e92, escalation_concurrency_constraints`).
  - **Live Docker Sample Evaluation (`scripts/run_sample_eval.py --base-url http://[::1]:8000 --count 100`)**: **`status: PASS`** (`database_dialect=postgresql`, `celery_eager_mode=False`, `calls_analyzed=145`, `unsafe_calls=67`, `open_escalations=66`, `audit_verified=True`, `audit_total_events=395`, `worker_completion_sec=0.108`, `total_elapsed_sec=0.934`, `accepted=0`, `duplicates=100` idempotently on populated DB).

---

## 10. Performance Impact

- Locking is scoped per `CallRecord` row (`SELECT ... FOR UPDATE`), so reviewers operating on different calls/escalations execute concurrently without blocking each other.
- Two new composite indexes (`ix_escalation_call_status`, `ix_finding_call_review_status`) accelerate per-call active escalation checks and pending finding retrieval.
- One extra lightweight unlocked `SELECT call_record_id` precedes `CallRecord` locking in `resolve_escalation()` to guarantee deadlock-free lock ordering; in `action == "IN_REVIEW"`, `SafetyFinding` rows are not locked at all.
- Audit appends serialize on PostgreSQL via `pg_advisory_xact_lock(84729109)` at the very end of the transaction immediately before `commit()`, eliminating multi-writer `sequence_num` retry contention.
- No 100K-call concurrency throughput benchmark was executed or extrapolated for escalation resolution.

---

## 11. Remaining Limitations

1. Running `pytest` inside the Docker `backend` container required setting `ENVIRONMENT=development` for the `pytest` command because `backend/tests/conftest.py` clears `API_ACCESS_TOKEN` at import time while `docker-compose.yml` configures `ENVIRONMENT=production`.
2. In the host environment, a pre-existing local Python listener occupied IPv4 `127.0.0.1:8000` alongside Docker's IPv6/dual-stack `:: 8000` port mapping; targeting `http://[::1]:8000` reached the live Docker PostgreSQL/Celery backend (`http://127.0.0.1:8000` hit the local process until stopped).
3. Live Playwright browser E2E specifically against Docker Nginx `:3000` and live container chaos/kill-restart fault injection were outside this task's execution scope.

---

## Final Verification Table

| Verification | Result | Evidence |
|---|---|---|
| Normal resolution | **PASS** | `test_normal_escalation_lifecycle_open_in_review_resolved_and_finding_sync` (`test_escalation_hardening.py`) & `test_critical_escalation_and_human_review_preserves_original_findings` (`test_review_escalation.py`) |
| Concurrent same-escalation resolution | **PASS** | `test_pg_concurrent_same_escalation_two_and_six_reviewers` (PostgreSQL 16.16 via `TEST_POSTGRES_URL`, `Barrier(2)` and `Barrier(6)` -> 1 `OK`, remaining `DuplicateReviewError`) |
| Different escalations concurrently | **PASS** | `test_pg_concurrent_different_escalations_both_succeed_without_deadlock` (PostgreSQL 16.16 via `TEST_POSTGRES_URL`, `Barrier(4)` -> 4/4 `RESOLVED`) |
| Finding synchronization | **PASS** | `test_normal_escalation_lifecycle_open_in_review_resolved_and_finding_sync`, `test_partial_escalation_and_partial_finding_resolution_consistency`, & `test_pg_concurrent_escalation_resolve_vs_finding_review_no_deadlock` (PostgreSQL 16.16) |
| Transaction rollback | **PASS** | `test_injected_failure_rolls_back_atomically_and_allows_clean_retry` (SQLite/API) & `test_pg_rollback_on_failure_preserves_consistency` (PostgreSQL 16.16) |
| Audit-chain integrity | **PASS** | `verify_audit_chain` in all escalation hardening & PostgreSQL concurrency tests (`395` events verified in live Docker PostgreSQL) & `test_audit_hash_chain_verification_and_tamper_detection` |
| Mandatory invariants | **PASS** | `test_invariants.py` (2/2) & `test_invariant_enforcement.py` (30/30) in `pytest backend/tests -v` |
| Backend regression suite | **PASS** | `.\.venv\Scripts\pytest.exe backend/tests -v` -> **`83 passed, 4 PostgreSQL-only skipped in 37.30s`** |
| Docker PostgreSQL verification | **PASS** | `migrate-1` (`4094b6f90a2a -> 7c3a8d1b5e92`), `test_escalation_postgres_concurrency.py` (**`4 passed in 2.70s`** against PostgreSQL 16.16), & `scripts/run_sample_eval.py --base-url http://[::1]:8000 --count 100` (`PASS`, `database_dialect=postgresql`, `celery_eager_mode=False`) |
