# VoiceGuard AI — Database Migration & Docker Runtime Fix Report

**Report Date**: 2026-12-06  
**Scope**: Database schema initialization, Alembic migration reconciliation, SQLite & PostgreSQL configuration, Dockerfiles, Docker Compose orchestration, readiness/auth guards, and regression verification.

---

## 1. Root Causes Discovered

Direct code inspection and SQLite inspection of `backend/voiceguard.db` and `./voiceguard.db` identified five concrete root causes:

1. **Dual Schema Creation (`Base.metadata.create_all()` vs. Alembic)**:
   - `backend/app/database/init_db.py` previously called `Base.metadata.create_all(bind=engine)` inside FastAPI `lifespan()` on every startup.
   - This created all 9 domain tables (`audit_logs`, `call_records`, `escalation_records`, `human_reviews`, `ingestion_batches`, `invariant_results`, `policy_versions`, `processing_errors`, `safety_findings`) **without** creating or stamping `alembic_version`.
   - When `alembic upgrade head` subsequently ran, Alembic found zero applied revisions in `alembic_version`, attempted to run `4094b6f90a2a_initial_schema` (`op.create_table('audit_logs', ...)`), and crashed with `sqlite3.OperationalError: table audit_logs already exists`, leaving `alembic_version` empty (`0` rows).
   - Running `uvicorn` directly still appeared to succeed because `init_database()` fell back on `Base.metadata.create_all()`.

2. **Test Suite Silently Touching Workspace SQLite (`backend/tests/conftest.py`)**:
   - `conftest.py` patched `session_mod.SessionLocal`, **not** `session_mod.engine` or `init_db`'s module-bound `engine`/`SessionLocal`, and used `create_all()` directly. Consequently, `TestClient(app)` lifespan touched the workspace's default SQLite file during pytest execution.

3. **CWD-Dependent Relative SQLite & `.env` Paths (`config.py`, `alembic.ini`)**:
   - Default `DATABASE_URL=sqlite:///./voiceguard.db` and `env_file=".env"` resolved differently depending on working directory: repo-root commands hit `./voiceguard.db` while `backend/` commands hit `backend/voiceguard.db` and ignored repo-root `../.env`.

4. **Missing `.dockerignore` & Monolithic Backend Migration Startup**:
   - Without `.dockerignore`, local `*.db`, `*.db-wal`, `*.db-shm`, and `.env` files were copied into the Docker build context.
   - `alembic upgrade head` ran inside the `backend` API container command rather than an isolated one-shot migration service, and `worker` did not verify schema readiness before consuming tasks.
   - `docker-compose.yml` exposed internal `postgres:5432` and `redis:6379` ports unnecessarily to the host.

5. **Frontend Dockerfile `npm ci` Fallback & Production Auth Config Check**:
   - `frontend/Dockerfile` used `RUN npm ci || npm install`, masking lockfile mismatches.
   - `frontend/nginx.conf` lacked `client_max_body_size` above Nginx's 1 MB default despite the backend supporting 10 MB upload batches.
   - `Settings.validate_production_constraints()` did not fail fast when `ENVIRONMENT=production` lacked `API_ACCESS_TOKEN`.

---

## 2. Files Modified / Created

- `backend/app/database/migrations.py` *(new)*: Controlled Alembic runner (`run_migrations`), schema parity inspector (`inspect_database_schema`), PostgreSQL advisory lock + file-backed SQLite migration lock, safe unstamped SQLite reconciliation (`INITIAL_REVISION = "4094b6f90a2a"`), and `verify_schema_at_head()`.
- `backend/app/database/migrate.py` *(new)*: CLI entrypoint `python -m app.database.migrate` (with `--verify-only` mode for workers/probes).
- `backend/app/database/init_db.py`: Removed `Base.metadata.create_all()`; enforces Alembic-first initialization or strict `verify_schema_at_head()` when `RUN_MIGRATIONS_ON_STARTUP=false` / production.
- `backend/alembic/env.py`: Eliminated `configparser` `%` password interpolation issues via direct SQLAlchemy engine creation; added managed connection forwarding and safe guard preventing raw `op.create_table()` crashes on unstamped legacy DBs.
- `backend/alembic.ini`: Added `path_separator = os`.
- `backend/app/core/config.py`: Resolved repository-root `.env`, normalized default `sqlite:///./voiceguard.db` to canonical `backend/voiceguard.db`, added `run_migrations_on_startup`, and enforced non-empty `API_ACCESS_TOKEN` in `ENVIRONMENT=production`.
- `backend/app/main.py`: Updated `/health` to perform an actual `SELECT 1` DB readiness probe (`503` if unavailable).
- `backend/app/utils/wait_for_services.py`: Fixed explicit `WAIT_FOR_REDIS=false` handling so the `migrate` service waits only for PostgreSQL.
- `docker-compose.yml`: Added dedicated one-shot `migrate` service (`restart: "no"`), wired `depends_on: migrate: condition: service_completed_successfully` for `backend` and `worker`, configured `RUN_MIGRATIONS_ON_STARTUP=false` on app/worker containers, switched `postgres` and `redis` from host `ports:` to internal `expose:`, and added worker `--verify-only` schema check.
- `.dockerignore` *(new)*: Excluded `*.db*`, `.env*`, `.venv/`, `frontend/node_modules/`, `frontend/dist/`, and caches from Docker build context.
- `Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`: Aligned backend CMD, removed `npm ci || npm install` fallback, and set `client_max_body_size 15m;`.
- `backend/tests/conftest.py`, `backend/tests/test_prod_security_llm.py`, `backend/tests/test_database_migrations.py` *(new)*, `scripts/run_e2e.py`, `.env.example`, `README.md`.

---

## 3. Database Initialization Changes

- `Base.metadata.create_all()` has been **removed** from application runtime (`init_db.py`) and isolated test fixtures (`conftest.py` now runs `run_migrations(engine=engine)`).
- In Docker (`docker-compose.yml`), the `migrate` service runs `python -m app.utils.wait_for_services && python -m app.database.migrate` **once** before `backend` or `worker` start.
- Both `backend` (`RUN_MIGRATIONS_ON_STARTUP=false`) and `worker` (`--verify-only`) verify `alembic_version` is at `head` and fail startup loudly (`SchemaReconciliationError`) if migrations have not completed.

---

## 4. SQLite Compatibility & Legacy Reconciliation Changes

- `inspect_database_schema()` inspects `sqlite_master` / information schema tables and columns alongside `alembic_version`.
- Fresh SQLite DBs execute `alembic upgrade head` cleanly.
- Existing unstamped SQLite DBs (all 9 tables present, empty or missing `alembic_version`) are checked table-by-table and column-by-column against ORM metadata. Only if 100% of expected tables and columns match does `run_migrations()` stamp `4094b6f90a2a` and upgrade to `head` — preserving all rows without dropping tables or deleting `.db` files.
- Partial or mismatched unstamped schemas raise `SchemaReconciliationError` immediately and preserve existing rows intact.
- Applied to workspace `backend/voiceguard.db`: reconciled empty `alembic_version` to `4094b6f90a2a (head)` while preserving all **45 calls**, **49 findings**, **360 invariant results**, **20 escalations**, **3 human reviews**, **1 policy version**, and **114 audit logs**.

---

## 5. PostgreSQL Deployment Changes

- Production enforces PostgreSQL (`ENVIRONMENT=production` rejects `sqlite://` in both `Settings` and `build_engine()`).
- PostgreSQL migrations serialize via session advisory lock `pg_advisory_lock(84729103)`.
- `alembic/env.py` bypasses INI `%` interpolation so URL-encoded PostgreSQL passwords work cleanly.
- `wait_for_services.py` sanitizes credentials from connection URIs in logs and tests PostgreSQL readiness via `SELECT 1`.

---

## 6. Docker Orchestration Changes

- Service startup chain: `postgres` (`pg_isready` healthy) → `migrate` (`service_completed_successfully`) + `redis` (`redis-cli ping` healthy) → `backend` (`/health` DB probe healthy) → `worker` (`--verify-only` + Celery `inspect ping`) → `frontend` (Nginx `wget` healthy).
- Inter-container communication uses Docker DNS names (`postgres`, `redis`, `backend`), internal DB/Redis ports are unexposed (`expose:` only), and named volumes (`pgdata`, `redisdata`) are preserved.

---

## 7. Security Improvements

- `ENVIRONMENT=production` now fails fast at startup if `API_ACCESS_TOKEN` is missing.
- Local `.env` was preserved untouched; `.env.example` updated with `RUN_MIGRATIONS_ON_STARTUP` and non-secret placeholders.
- `docker-compose.yml` requires `POSTGRES_PASSWORD` and `API_ACCESS_TOKEN` via environment interpolation.
- `.dockerignore` blocks `.env*` and local `.db` files from entering Docker image layers.

---

## 8. Tests Executed & Exact Results

| Check | Outcome | Exact Output |
|---|---|---|
| `.\.venv\Scripts\pytest.exe backend/tests -v` | **PASS** | **46 passed, 0 failed** in `10.36s` (38 existing + 8 new tests in `test_database_migrations.py`) |
| Legacy local SQLite reconciliation (`python -m app.database.migrate`, `alembic upgrade head`, `alembic current`) | **PASS** | Reconciled `backend/voiceguard.db` to `4094b6f90a2a (head)`; preserved 45 calls, 49 findings, 360 invariants, 20 escalations, 3 reviews, 114 audit logs |
| PostgreSQL migration DDL SQL compilation (`test_postgres_offline_migration_sql_compilation`) | **PASS** (offline SQL) | Compiled PostgreSQL DDL (`TIMESTAMP WITH TIME ZONE`, `JSON`, all 9 tables + `alembic_version`) |
| `docker-compose.yml` YAML validation (`yaml.safe_load`) | **PASS** | Parsed all 6 services (`postgres`, `redis`, `migrate`, `backend`, `worker`, `frontend`) and dependencies |
| `Push-Location frontend; npm run build; Pop-Location` | **PASS** | `tsc && vite build` exited `0` in `11.58s` |
| `.\.venv\Scripts\python.exe -u scripts/run_e2e.py` | **PASS** | `1 passed (7.3s)` (`3.8s` browser test): ran `app.database.migrate` then `uvicorn` (`RUN_MIGRATIONS_ON_STARTUP=false`) + Vite + Chromium, verifying auth, all 9 views, call ingestion, audit verify, sign out |

---

## 9. Docker Verification Results

- **Docker Engine / Compose Runtime (`docker build`, `docker compose up`, live PostgreSQL 16 container, live Redis 7 container, live Celery container worker)**: **NOT VERIFIED** on this host because `docker` CLI is unavailable (`docker : The term 'docker' is not recognized...` even outside sandbox).
- All Dockerfiles (`Dockerfile`, `frontend/Dockerfile`), `frontend/nginx.conf`, `.dockerignore`, `wait_for_services.py`, `migrate.py`, and `docker-compose.yml` are prepared and validated statically for immediate execution on a Docker host.

---

## 10. Remaining Limitations

1. Live `docker compose up --build` against PostgreSQL 16 + Redis 7 + Celery worker containers must still be executed on a Docker-enabled host to complete runtime container verification (and confirm `npm ci` inside `node:22-alpine`).
2. Note on directories: all updates above were applied in the active workspace (`c:\Users\Ravi Raj Choubey\OneDrive\Desktop\CSS_CHAPTER2\project\AI Voice Agent Safety & Invariant Verification`). Because a mirror copy exists at `C:\Projects\VoiceGuard`, sync those updated files to `C:\Projects\VoiceGuard` (excluding `.venv` / `.db`) if building Docker from `C:\Projects\VoiceGuard`.
