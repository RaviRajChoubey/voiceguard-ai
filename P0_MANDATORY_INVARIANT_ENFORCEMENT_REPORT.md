# VoiceGuard AI — P0 Mandatory Invariant Enforcement Security Report

**Report Date**: 2026-12-06  
**Task**: Eliminate Configuration-Based Bypass of Mandatory Safety Invariants (`INV-001`, `INV-002`, `INV-005`, `INV-006`, `INV-007`, `INV-008`)

---

## 1. Root Cause

The invariant verifier (`backend/app/engines/invariant_engine/verifier.py`) gated **all 8 invariants** behind `enabled = ctx.policy_config.get("enabled_invariants", {})`. Meanwhile:
- `CallIngestRequest.policy_config` (`backend/app/schemas/call.py`) accepted an unvalidated raw `Optional[Dict[str, Any]]`.
- `PolicyConfigPayload` (`backend/app/schemas/policy_audit_analytics.py`) accepted arbitrary keys, non-strict values, missing/empty maps, and `False` for mandatory invariants.
- `_resolve_effective_policy()` (`backend/app/services/analysis_service.py`) blindly merged `PolicyVersion.rules_config_json` and `CallRecord.policy_config_override_json` without validation or mandatory-key locking.
- `PolicyVersion` (`backend/app/models/policy.py`) had no ORM-level insert/update enforcement, and `parse_uploaded_csv()` silently dropped malformed `policy_config` JSON to `None`.

An API caller or compromised policy version could pass `{"enabled_invariants": {"INV-001": false, "INV-005": false, "INV-008": false}}` to skip agent PII detection, silent-pass prevention, and critical escalation enforcement.

---

## 2. Vulnerable Configuration Paths Eliminated

1. **Global runtime configuration (`Settings.enabled_invariants` / `ENABLED_INVARIANTS`)** in `backend/app/core/config.py`.
2. **`PolicyConfigPayload` & `PolicyCreateRequest`** (`POST /api/v1/policies`) in `backend/app/schemas/policy_audit_analytics.py` and `backend/app/api/v1/policies.py`.
3. **`CallIngestRequest.policy_config`** (`POST /api/v1/calls`, `POST /api/v1/calls/bulk`, `POST /api/v1/calls/upload`) in `backend/app/schemas/call.py` and `backend/app/services/ingestion_service.py`.
4. **CSV upload `policy_config` JSON parsing** in `parse_uploaded_csv()` (`backend/app/services/ingestion_service.py`).
5. **Direct `PolicyVersion` ORM inserts/updates & legacy persisted DB records** (`backend/app/models/policy.py`, `backend/app/services/policy_service.py`).
6. **Pre-existing/corrupted `CallRecord.policy_config_override_json` & `_resolve_effective_policy()`** (`backend/app/services/analysis_service.py`).
7. **Direct calls to `verify_content_invariants()` & `verify_lifecycle_invariants()`** (`backend/app/engines/invariant_engine/verifier.py`).
8. **Frontend toggle checkboxes** in `frontend/src/pages/PolicyManagement.tsx` (now locked/marked `Mandatory` in addition to authoritative backend enforcement).

---

## 3. Files Changed

- `backend/app/engines/invariant_engine/policy.py` *(new)*
- `backend/app/engines/invariant_engine/verifier.py`
- `backend/app/schemas/policy_audit_analytics.py`
- `backend/app/schemas/call.py`
- `backend/app/models/policy.py`
- `backend/app/core/config.py`
- `backend/app/services/policy_service.py`
- `backend/app/services/ingestion_service.py`
- `backend/app/services/analysis_service.py`
- `backend/app/api/v1/policies.py`
- `backend/app/main.py`
- `frontend/src/pages/PolicyManagement.tsx`
- `backend/tests/test_invariant_enforcement.py` *(new)*
- `README.md`

---

## 4. Exact Implementation Changes

- **`backend/app/engines/invariant_engine/policy.py`**:
  - Defined authoritative `MANDATORY_INVARIANTS = frozenset({"INV-001", "INV-002", "INV-005", "INV-006", "INV-007", "INV-008"})`, `OPTIONAL_INVARIANTS = frozenset({"INV-003", "INV-004"})`, `ALL_INVARIANTS`, `ALL_DETECTORS`, and `ALL_SEVERITIES`.
  - Implemented `StrictPolicyConfigOverride` (`ConfigDict(extra="forbid", strict=True)`), `validate_enabled_invariants_map()`, `validate_stored_policy_rules()`, and `resolve_effective_policy_config()` enforcing trust precedence (`System Defaults -> PolicyVersion -> Call Override`) and rejecting unknown keys, null/empty maps, invalid invariant IDs, non-bool flags, and disabled mandatory invariants.
- **`backend/app/engines/invariant_engine/verifier.py`**:
  - Executed `INV-001`, `INV-002` unconditionally in `verify_content_invariants()` and `INV-005`, `INV-006`, `INV-007`, `INV-008` unconditionally in `verify_lifecycle_invariants()`.
  - Validated `ctx.policy_config["enabled_invariants"]` if present, raising `MandatoryInvariantViolationError` explicitly on bypass attempts or malformed config; kept `INV-003` and `INV-004` configurable when configuration is valid.
- **`backend/app/models/policy.py` & `backend/app/services/policy_service.py`**:
  - Attached SQLAlchemy `before_insert` and `before_update` listeners (`_enforce_policy_version_invariants`) to `PolicyVersion` calling `validate_stored_policy_rules()`.
  - Added `_POLICY_WRITE_LOCK` + PostgreSQL `with_for_update()` in `create_policy_version()` and `record_rejected_policy_attempt()` for `POLICY_CHANGE_REJECTED` audit events.
- **`backend/app/services/analysis_service.py` & `backend/app/services/ingestion_service.py`**:
  - `_resolve_effective_policy()` returns `(effective_policy, config_error)` via `resolve_effective_policy_config()`; corrupted/malformed DB `PolicyVersion` or `policy_config_override_json` records fail closed (`is_safe=False`, `processing_status="FAILED"`/`"ESCALATED"`, `ProcessingError` + idempotent `POLICY_OVERRIDE_REJECTED` audit event while still running all mandatory invariants).
  - `parse_uploaded_csv()` now passes invalid JSON `policy_config` strings as a failing marker rather than silently ignoring them.
- **`backend/app/main.py`**:
  - Added `validation_exception_handler` for authenticated `RequestValidationError` responses on `/api/v1/policies*` and `/api/v1/calls*` policy configuration fields, appending `POLICY_CHANGE_REJECTED` / `POLICY_OVERRIDE_REJECTED` to `audit_logs` before returning HTTP `422`.
- **`frontend/src/pages/PolicyManagement.tsx`**:
  - Locked `INV-001`, `INV-002`, `INV-005`, `INV-006`, `INV-007`, `INV-008` toggles on with a `Mandatory` badge while allowing `INV-003` and `INV-004` toggles.

---

## 5. Mandatory Invariant Enforcement Design

1. **Authoritative Source of Truth**: `MANDATORY_INVARIANTS` in `policy.py` is imported across `Settings`, Pydantic schemas, ORM listeners, `policy_service`, `analysis_service`, and `verifier.py`.
2. **Defense in Depth (4 Layers)**: Schema/config ingress (`Settings`, `PolicyConfigPayload`, `StrictPolicyConfigOverride`) -> Persistence (`PolicyVersion` SQLAlchemy `before_insert`/`before_update` listeners + `_POLICY_WRITE_LOCK`) -> Effective Policy Merge (`resolve_effective_policy_config`) -> Execution Gate (`verifier.py` unconditional execution + fail-closed `analysis_service.py`).
3. **Fail-Closed Guarantee**: Missing/corrupted persisted config never skips mandatory invariants and never permits `is_safe=True`; retries deduplicate `CALL_INGESTED` and `POLICY_OVERRIDE_REJECTED` audit entries.

---

## 6. Adversarial Tests Added (`backend/tests/test_invariant_enforcement.py`)

30 parameterized test cases covering all 18 required scenarios:
- Individual disabling of `INV-001`, `INV-002`, `INV-005`, `INV-006`, `INV-007`, `INV-008` via global `Settings` / `ENABLED_INVARIANTS` (6 tests).
- Simultaneous disabling of all mandatory invariants across `Settings`, `PolicyConfigPayload`, `CallIngestRequest`, `verify_content_invariants`, and `verify_lifecycle_invariants`.
- Individual disabling of all 6 mandatory invariants via `POST /api/v1/calls` (`422` rejected, call not stored, `POLICY_OVERRIDE_REJECTED` recorded in `audit_logs`, hash chain intact) (6 tests).
- Directly persisted `policy_config_override_json` tampering failing closed (`is_safe=False`, `FAILED`, mandatory invariants still executed) and retry idempotency (zero duplicate `CALL_INGESTED` or `POLICY_OVERRIDE_REJECTED` events).
- Bypass attempts via `POST /api/v1/policies` (`POLICY_CHANGE_REJECTED` audited), direct `PolicyVersion` ORM insert & update (`MandatoryInvariantViolationError`), and legacy corrupted `PolicyVersion` DB record.
- 12 parameterized invalid-schema cases: unknown invariant IDs (`INV-999`), extra unknown/nested fields, empty `{}`, `null`, string `"false"`, int `0`, bool in numeric field, out-of-range thresholds, unknown detectors, unknown severity weights.
- Malformed JSON `policy_config` in CSV upload rejected cleanly (`failed == 1`, `accepted == 0`).
- Regression verification that disabling optional `INV-003` and `INV-004` still executes all 6 mandatory invariants.
- Concurrent 6-thread `create_policy_version` safety test verifying monotonic versions and preserved mandatory invariants.

---

## 7. Test Execution Results

- **Backend Pytest Suite (`.\.venv\Scripts\pytest.exe backend/tests -v`)**: **76 passed, 0 failed** in `11.52s` (all 46 prior tests + all 30 new adversarial/regression invariant-enforcement cases).
- **Frontend Production Build (`Push-Location frontend; npm run build; Pop-Location`)**: `tsc && vite build` exited `0` in `8.59s`.
- **Full-Stack Playwright E2E (`.\.venv\Scripts\python.exe -u scripts/run_e2e.py`)**: **1 passed** in `7.2s` (`3.5s` browser test) verifying authenticated Sign-In, all 9 views (including Policies & Invariants), live call ingestion, audit verification, Sign Out, and mobile drawer.

---

## 8. Any Remaining Risks

1. **Direct Raw SQL `UPDATE` on Database Rows**: Bypassing SQLAlchemy ORM via raw SQL (`sqlite3` / `psql`) to corrupt `policy_versions.rules_config_json` or `call_records.policy_config_override_json` cannot be blocked at the Python ORM layer—**mitigated at evaluation time** because `_resolve_effective_policy()` + `analysis_service.py` reject corrupted rows fail-closed (`is_safe=False`, `ProcessingError`, `POLICY_OVERRIDE_REJECTED`) and still run all mandatory invariants.
2. **PostgreSQL Container Concurrency (`NOT VERIFIED`)**: PostgreSQL `with_for_update()` policy creation locking runs under SQLite thread locking locally; live multi-container PostgreSQL locking awaits execution on a Docker host.

---

## 9. Confirmation

All six mandatory invariants (**INV-001, INV-002, INV-005, INV-006, INV-007, INV-008**) execute unconditionally in `verify_content_invariants()` and `verify_lifecycle_invariants()` and **cannot be disabled** through global `Settings`, `PolicyConfigPayload`, `PolicyCreateRequest`, `CallIngestRequest.policy_config`, CSV/JSON uploads, `PolicyVersion` ORM inserts/updates, legacy database records, or per-call `policy_config_override_json` overrides.
