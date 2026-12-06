"""Regression tests for database initialization, Alembic migrations, SQLite reconciliation, concurrency, and readiness."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import sqlite3

from alembic import command
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.database.base import Base
from app.database.init_db import init_database
from app.database import migrate as migrate_cli
from app.database.migrations import (
    INITIAL_REVISION,
    SchemaReconciliationError,
    build_alembic_config,
    get_head_revision,
    inspect_database_schema,
    run_migrations,
    verify_schema_at_head,
)
from app.database.session import build_engine
import app.database.session as session_mod
from app.main import app
from app.models.call import CallRecord
from app.models.policy import PolicyVersion
from app.services.audit_service import append_audit_event
from app.services.policy_service import default_policy_config
from app.utils import wait_for_services


def _seed_sample_record(engine) -> None:
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)
    with Session() as db:
        policy = PolicyVersion(
            version_number=1,
            name="Legacy Policy",
            description="Created before alembic_version existed",
            is_active=True,
            rules_config_json=default_policy_config(),
            created_by="legacy-test",
        )
        db.add(policy)
        db.flush()
        call = CallRecord(
            call_id="LEGACY-CALL-0001",
            idempotency_key="legacy-idem-0001",
            agent_id="agent-legacy",
            customer_id="cust-legacy",
            call_timestamp=datetime.now(timezone.utc),
            duration_seconds=42,
            transcript_json=[{"speaker": "agent", "text": "Hello, how can I assist?"}],
            transcript_text="agent: Hello, how can I assist?",
            agent_metadata_json={},
            policy_version_id=policy.id,
            processing_status="COMPLETED",
            risk_score=0.0,
            risk_level="LOW",
            is_safe=True,
            violation_count=0,
            critical_violation_count=0,
            invariants_passed=True,
        )
        db.add(call)
        append_audit_event(
            db,
            event_type="CALL_ANALYZED",
            entity_type="CallRecord",
            entity_id="LEGACY-CALL-0001",
            call_id="LEGACY-CALL-0001",
            actor="legacy-test",
            payload={"preserved": True},
        )
        db.commit()


def test_fresh_sqlite_migration_and_repeat_idempotency(tmp_path):
    db_file = tmp_path / "fresh.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    head_rev = get_head_revision()
    try:
        report1 = run_migrations(engine=engine)
        assert report1.action == "upgraded_fresh"
        assert report1.current_revisions == [head_rev]
        assert report1.adopted_legacy_schema is False

        report2 = run_migrations(engine=engine)
        assert report2.action == "verified_or_upgraded"
        assert report2.current_revisions == [head_rev]

        state = verify_schema_at_head(engine=engine)
        assert state.matches_expected_schema
        assert head_rev in state.current_revisions
    finally:
        engine.dispose()


def test_legacy_sqlite_missing_or_empty_alembic_version_reconciles_and_preserves_records(tmp_path):
    db_file = tmp_path / "legacy_unstamped.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    head_rev = get_head_revision()
    try:
        # Simulate prior Base.metadata.create_all() + empty alembic_version table (exact reported state)
        Base.metadata.create_all(bind=engine)
        _seed_sample_record(engine)
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"))

        report = run_migrations(engine=engine)
        assert report.action == "adopted_legacy_schema_and_upgraded"
        assert report.adopted_legacy_schema is True
        assert report.current_revisions == [head_rev]

        # Re-running migration remains idempotent and preserves every existing row
        report_again = run_migrations(engine=engine)
        assert report_again.action == "verified_or_upgraded"

        with engine.connect() as conn:
            call_count = conn.execute(text("SELECT count(*) FROM call_records WHERE call_id = 'LEGACY-CALL-0001'")).scalar_one()
            audit_count = conn.execute(text("SELECT count(*) FROM audit_logs")).scalar_one()
            policy_count = conn.execute(text("SELECT count(*) FROM policy_versions")).scalar_one()
        assert call_count == 1
        assert audit_count == 1
        assert policy_count == 1
    finally:
        engine.dispose()


def test_partial_or_mismatched_unstamped_schema_fails_safely_without_dropping_data(tmp_path):
    db_file = tmp_path / "partial.db"
    with sqlite3.connect(db_file) as raw:
        raw.execute("CREATE TABLE audit_logs (id TEXT PRIMARY KEY, custom_col TEXT)")
        raw.execute("INSERT INTO audit_logs (id, custom_col) VALUES ('keep-me', 'important')")
        raw.commit()

    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        with pytest.raises(SchemaReconciliationError, match="Missing tables"):
            run_migrations(engine=engine)

        # Verify existing rows and table were never dropped or overwritten
        with sqlite3.connect(db_file) as raw:
            val = raw.execute("SELECT custom_col FROM audit_logs WHERE id = 'keep-me'").fetchone()
        assert val == ("important",)
    finally:
        engine.dispose()


def test_migration_failure_blocks_application_startup(tmp_path, monkeypatch):
    db_file = tmp_path / "unmigrated.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_mod, "engine", engine)
    monkeypatch.setattr(session_mod, "SessionLocal", TestingSession)
    monkeypatch.setenv("RUN_MIGRATIONS_ON_STARTUP", "false")
    get_settings.cache_clear()

    try:
        with pytest.raises(SchemaReconciliationError, match="not at Alembic head"):
            with TestClient(app):
                pass
    finally:
        get_settings.cache_clear()
        engine.dispose()


def test_unmanaged_alembic_cli_fails_gracefully_without_audit_logs_crash(tmp_path):
    db_file = tmp_path / "legacy_cli.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        Base.metadata.create_all(bind=engine)
    finally:
        engine.dispose()

    cfg = build_alembic_config(f"sqlite:///{db_file.as_posix()}")
    with pytest.raises(RuntimeError, match="python -m app.database.migrate"):
        command.upgrade(cfg, "head")


def test_postgres_offline_migration_sql_compilation():
    statements: list[str] = []
    cfg = build_alembic_config("postgresql+psycopg://voiceguard:secret%40pass@postgres:5432/voiceguard")
    cfg.attributes["database_url"] = "postgresql+psycopg://voiceguard:secret%40pass@postgres:5432/voiceguard"
    cfg.output_buffer = type(
        "_CaptureBuffer",
        (),
        {"write": lambda _self, s: statements.append(s), "flush": lambda _self: None},
    )()

    command.upgrade(cfg, "head", sql=True)
    rendered = "\n".join(statements)
    assert "CREATE TABLE audit_logs" in rendered
    assert "CREATE TABLE call_records" in rendered
    assert "CREATE TABLE user_accounts" in rendered
    assert "CREATE TABLE user_sessions" in rendered
    assert "ck_user_role_valid" in rendered
    assert "uq_human_reviews_escalation_resolved" in rendered
    assert "ck_escalation_status_valid" in rendered
    assert "ck_finding_review_status_valid" in rendered
    assert "prevent_audit_log_mutation" in rendered
    assert "trg_audit_logs_no_update_delete" in rendered
    assert "trg_audit_logs_no_truncate" in rendered
    assert "TIMESTAMP WITH TIME ZONE" in rendered
    assert "JSON" in rendered
    assert "alembic_version" in rendered


def test_concurrent_migration_startup_serialization(tmp_path):
    db_file = tmp_path / "concurrent.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    head_rev = get_head_revision()

    def _worker_run():
        eng = build_engine(db_url)
        try:
            return run_migrations(engine=eng).current_revisions
        finally:
            eng.dispose()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _i: _worker_run(), range(6)))

    assert all(r == [head_rev] for r in results)


def test_worker_verify_cli_and_dependency_failure_handling(tmp_path, monkeypatch):
    db_file = tmp_path / "worker_check.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = build_engine(db_url)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)

    monkeypatch.setattr(session_mod, "engine", engine)
    monkeypatch.setattr(session_mod, "SessionLocal", TestingSession)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()

    try:
        # Unmigrated DB fails --verify-only check
        with pytest.raises(SchemaReconciliationError):
            migrate_cli.main(["--verify-only"])

        # After controlled migration, --verify-only succeeds
        assert migrate_cli.main([]) == 0
        assert migrate_cli.main(["--verify-only"]) == 0

        # Health endpoint fails 503 if DB query raises after startup
        with TestClient(app) as tc:
            assert tc.get("/health").status_code == 200

            def _broken_session():
                raise RuntimeError("simulated db outage")

            monkeypatch.setattr(session_mod, "SessionLocal", _broken_session)
            resp = tc.get("/health")
            assert resp.status_code == 503
    finally:
        get_settings.cache_clear()
        engine.dispose()

    # wait_for_services must fail cleanly without leaking password in exception text
    with pytest.raises(TimeoutError) as pg_exc:
        wait_for_services.wait_for_postgres(
            "postgresql+psycopg://voiceguard:TopSecretPass123@127.0.0.1:1/voiceguard",
            timeout_seconds=0.1,
        )
    assert "TopSecretPass123" not in str(pg_exc.value)
    assert "127.0.0.1:1" in str(pg_exc.value)
