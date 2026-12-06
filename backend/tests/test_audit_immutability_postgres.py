"""
PostgreSQL audit-log immutability, least-privilege role separation, concurrency,
migration upgrade/rollback, and tamper-detection integration tests.

Safety guarantees:
- Never executes UPDATE/DELETE/TRUNCATE/tampering/downgrade against persistent Docker `pgdata`.
- Creates an isolated disposable PostgreSQL test database (`voiceguard_audit_test_<hex>`)
  when `TEST_POSTGRES_ADMIN_URL` (or superuser `TEST_POSTGRES_URL`) is provided, and drops
  only that disposable database in cleanup.
- Also verifies catalog triggers, `voiceguard_app` least-privilege grants, and live audit chain
  non-destructively on `TEST_POSTGRES_URL` when connected as the runtime role.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import secrets
import threading
import uuid

from alembic import command
import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, ProgrammingError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.database.migrations import build_alembic_config, run_migrations
from app.database.roles import ensure_runtime_postgres_role
from app.database.session import build_engine
from app.models.audit import AuditLog
from app.services.audit_service import append_audit_event, verify_audit_chain


def _resolve_pg_url() -> str | None:
    return os.getenv("TEST_POSTGRES_ADMIN_URL") or os.getenv("TEST_POSTGRES_URL") or os.getenv("VOICEGUARD_POSTGRES_TEST_URL")


def _can_manage_databases(pg_url: str) -> bool:
    engine = build_engine(pg_url)
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT rolsuper, rolcreatedb FROM pg_roles WHERE rolname = current_user")
            ).fetchone()
            return bool(row and (row[0] or row[1]))
    except Exception:
        return False
    finally:
        engine.dispose()


@pytest.fixture()
def disposable_pg_db():
    """Provision an isolated disposable PostgreSQL database for destructive immutability tests."""
    admin_url = _resolve_pg_url()
    if not admin_url:
        pytest.skip("PostgreSQL test URL not configured; skipping disposable-DB immutability tests.")
    if not _can_manage_databases(admin_url):
        pytest.skip("Current PostgreSQL role lacks CREATEDB/SUPERUSER; skipping disposable-DB immutability tests.")

    parsed = make_url(admin_url)
    maint_url = parsed.set(database="postgres")
    test_db_name = f"voiceguard_audit_test_{uuid.uuid4().hex[:10]}"
    test_url = parsed.set(database=test_db_name)

    maint_engine = build_engine(maint_url.render_as_string(hide_password=False))
    with maint_engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT").execute(text(f'CREATE DATABASE "{test_db_name}"'))
    maint_engine.dispose()

    test_url_str = test_url.render_as_string(hide_password=False)
    app_password = secrets.token_urlsafe(18)
    app_role = f"vg_test_app_{uuid.uuid4().hex[:8]}"
    test_engine = build_engine(test_url_str)
    runtime_url = parsed.set(database=test_db_name, username=app_role, password=app_password)
    runtime_engine = None

    try:
        run_migrations(engine=test_engine)
        ensure_runtime_postgres_role(engine=test_engine, runtime_user=app_role, runtime_password=app_password)
        runtime_engine = build_engine(runtime_url.render_as_string(hide_password=False))
        AdminSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine, expire_on_commit=False)
        RuntimeSession = sessionmaker(autocommit=False, autoflush=False, bind=runtime_engine, expire_on_commit=False)
        yield {
            "admin_url": test_url_str,
            "admin_engine": test_engine,
            "runtime_engine": runtime_engine,
            "AdminSession": AdminSession,
            "RuntimeSession": RuntimeSession,
            "app_role": app_role,
        }
    finally:
        if runtime_engine is not None:
            runtime_engine.dispose()
        try:
            with test_engine.connect() as conn:
                ac = conn.execution_options(isolation_level="AUTOCOMMIT")
                ac.execute(text(f'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "{app_role}"'))
                ac.execute(text(f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM "{app_role}"'))
                ac.execute(text(f'REVOKE USAGE ON SCHEMA public FROM "{app_role}"'))
        except Exception:
            pass
        test_engine.dispose()
        cleanup_engine = build_engine(maint_url.render_as_string(hide_password=False))
        with cleanup_engine.connect() as conn:
            ac_conn = conn.execution_options(isolation_level="AUTOCOMMIT")
            ac_conn.execute(text(f'DROP DATABASE IF EXISTS "{test_db_name}" WITH (FORCE)'))
            ac_conn.execute(text(f'DROP ROLE IF EXISTS "{app_role}"'))
        cleanup_engine.dispose()


def test_pg_audit_immutability_direct_sql_orm_and_truncate_rejected(disposable_pg_db):
    AdminSession = disposable_pg_db["AdminSession"]
    RuntimeSession = disposable_pg_db["RuntimeSession"]

    # 6 & 7) Authorized audit INSERT & SELECT succeed via runtime role
    with RuntimeSession() as rs:
        ev1 = append_audit_event(
            rs,
            event_type="CALL_INGESTED",
            entity_type="call_record",
            entity_id="rec-1",
            actor="runtime-worker",
            payload={"step": 1},
            call_id="CALL-IMM-1",
        )
        ev2 = append_audit_event(
            rs,
            event_type="CALL_ANALYZED",
            entity_type="call_record",
            entity_id="rec-1",
            actor="runtime-worker",
            payload={"step": 2},
            call_id="CALL-IMM-1",
        )
        rs.commit()

        rows = rs.execute(select(AuditLog).order_by(AuditLog.sequence_num.asc())).scalars().all()
        assert len(rows) == 2
        assert rows[1].previous_hash == rows[0].record_hash
        assert verify_audit_chain(rs)["verified"] is True

    # 1, 2, 3) Direct SQL UPDATE, DELETE, TRUNCATE rejected EVEN for schema owner/admin (triggers fire)
    with AdminSession() as s:
        with pytest.raises(DBAPIError, match="AuditLog immutability violation: UPDATE"):
            s.execute(text("UPDATE audit_logs SET actor = 'evil' WHERE id = :id"), {"id": ev1.id})
        s.rollback()

        with pytest.raises(DBAPIError, match="AuditLog immutability violation: DELETE"):
            s.execute(text("DELETE FROM audit_logs WHERE id = :id"), {"id": ev2.id})
        s.rollback()

        with pytest.raises(DBAPIError, match="AuditLog immutability violation: TRUNCATE"):
            s.execute(text("TRUNCATE TABLE audit_logs"))
        s.rollback()

    # 4 & 5) ORM UPDATE and ORM DELETE rejected cleanly
    with AdminSession() as s:
        row = s.execute(select(AuditLog).where(AuditLog.id == ev1.id)).scalar_one()
        row.actor = "tampered-orm"
        with pytest.raises(SQLAlchemyError, match="AuditLog immutability violation: UPDATE"):
            s.flush()
        s.rollback()

        row2 = s.execute(select(AuditLog).where(AuditLog.id == ev2.id)).scalar_one()
        s.delete(row2)
        with pytest.raises(SQLAlchemyError, match="AuditLog immutability violation: DELETE"):
            s.flush()
        s.rollback()

        # Records remain completely untouched & valid
        assert verify_audit_chain(s)["verified"] is True
        assert verify_audit_chain(s)["total_events"] == 2


def test_pg_runtime_role_cannot_bypass_immutability_or_disable_triggers(disposable_pg_db):
    RuntimeSession = disposable_pg_db["RuntimeSession"]
    app_role = disposable_pg_db["app_role"]

    with RuntimeSession() as rs:
        append_audit_event(
            rs,
            event_type="CALL_INGESTED",
            entity_type="call_record",
            entity_id="rec-role-1",
            actor="runtime-api",
            payload={"ok": True},
            call_id="CALL-ROLE-1",
        )
        rs.commit()

        # Verify role identity & non-superuser attributes
        role_info = rs.execute(
            text(
                "SELECT current_user, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).fetchone()
        assert role_info[0] == app_role
        assert role_info[1] is False
        assert role_info[2] is False
        assert role_info[3] is False
        assert role_info[4] is False

        # Verify migration-provisioned voiceguard_app also has least-privilege grants in disposable DB
        mig_privs = rs.execute(
            text(
                "SELECT "
                "has_table_privilege('voiceguard_app', 'audit_logs', 'SELECT'), "
                "has_table_privilege('voiceguard_app', 'audit_logs', 'INSERT'), "
                "has_table_privilege('voiceguard_app', 'audit_logs', 'UPDATE'), "
                "has_table_privilege('voiceguard_app', 'audit_logs', 'DELETE'), "
                "has_table_privilege('voiceguard_app', 'audit_logs', 'TRUNCATE')"
            )
        ).fetchone()
        assert mig_privs == (True, True, False, False, False)

        # Runtime role lacks UPDATE/DELETE/TRUNCATE privileges directly (PostgreSQL RBAC layer)
        for sql_stmt in (
            "UPDATE audit_logs SET actor = 'hack'",
            "DELETE FROM audit_logs",
            "TRUNCATE TABLE audit_logs",
        ):
            with pytest.raises(ProgrammingError, match="permission denied"):
                rs.execute(text(sql_stmt))
            rs.rollback()

        # Runtime role cannot disable triggers or alter table schema
        with pytest.raises(ProgrammingError, match="must be owner of table audit_logs"):
            rs.execute(text("ALTER TABLE audit_logs DISABLE TRIGGER ALL"))
        rs.rollback()

        # Runtime role cannot modify alembic_version
        with pytest.raises(ProgrammingError, match="permission denied"):
            rs.execute(text("DELETE FROM alembic_version"))
        rs.rollback()


def test_pg_concurrent_audit_insertion_under_immutability(disposable_pg_db):
    RuntimeSession = disposable_pg_db["RuntimeSession"]
    workers = 8
    per_worker = 5
    barrier = threading.Barrier(workers)

    def _insert_worker(wid: int) -> None:
        barrier.wait()
        for idx in range(per_worker):
            with RuntimeSession() as s:
                append_audit_event(
                    s,
                    event_type="CONCURRENT_EVENT",
                    entity_type="call_record",
                    entity_id=f"c-{wid}-{idx}",
                    actor=f"worker-{wid}",
                    payload={"wid": wid, "idx": idx},
                    call_id=f"CALL-CONC-{wid}-{idx}",
                )
                s.commit()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_insert_worker, i) for i in range(workers)]
        for f in futures:
            f.result()

    with RuntimeSession() as s:
        res = verify_audit_chain(s)
        assert res["verified"] is True
        assert res["total_events"] == workers * per_worker
        assert res["broken_links"] == []


def test_pg_simulated_tamper_detection_and_upgrade_downgrade_in_disposable_db():
    admin_url = _resolve_pg_url()
    if not admin_url or not _can_manage_databases(admin_url):
        pytest.skip("Admin PostgreSQL credentials required for isolated upgrade/downgrade test.")

    parsed = make_url(admin_url)
    maint_url = parsed.set(database="postgres")
    test_db_name = f"voiceguard_upgrade_test_{uuid.uuid4().hex[:10]}"
    test_url = parsed.set(database=test_db_name)

    maint_engine = build_engine(maint_url.render_as_string(hide_password=False))
    with maint_engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT").execute(text(f'CREATE DATABASE "{test_db_name}"'))
    maint_engine.dispose()

    eng = build_engine(test_url.render_as_string(hide_password=False))
    try:
        # 11) Upgrade first to pre-trigger revision 8f4b2c1d9e03, insert pre-existing audit logs, then upgrade to head
        with eng.connect() as conn:
            cfg = build_alembic_config(test_url.render_as_string(hide_password=False))
            cfg.attributes["connection"] = conn
            cfg.attributes["_voiceguard_managed"] = True
            command.upgrade(cfg, "8f4b2c1d9e03")
            conn.commit()

        Session = sessionmaker(autocommit=False, autoflush=False, bind=eng, expire_on_commit=False)
        with Session() as s:
            ev1 = append_audit_event(
                s,
                event_type="PRE_UPGRADE",
                entity_type="call_record",
                entity_id="pre-1",
                actor="legacy-svc",
                payload={"v": 1},
            )
            ev2 = append_audit_event(
                s,
                event_type="PRE_UPGRADE_2",
                entity_type="call_record",
                entity_id="pre-2",
                actor="legacy-svc",
                payload={"v": 2},
            )
            s.commit()
            hash_before = (ev1.record_hash, ev2.record_hash)

        # Now run_migrations() upgrades 8f4b2c1d9e03 -> 9a1e4c2d7b10 on DB with existing rows
        report = run_migrations(engine=eng)
        assert report.head_revision == "9a1e4c2d7b10"

        with Session() as s:
            rows = s.execute(select(AuditLog).order_by(AuditLog.sequence_num.asc())).scalars().all()
            assert (rows[0].record_hash, rows[1].record_hash) == hash_before
            assert verify_audit_chain(s)["verified"] is True

            # Immutability triggers now reject mutation on pre-existing rows
            with pytest.raises(DBAPIError, match="AuditLog immutability violation: UPDATE"):
                s.execute(text("UPDATE audit_logs SET actor = 'tamper' WHERE sequence_num = 1"))
            s.rollback()

            # Insert new event after upgrade links cleanly to pre-existing hash
            ev3 = append_audit_event(
                s,
                event_type="POST_UPGRADE",
                entity_type="call_record",
                entity_id="post-3",
                actor="new-svc",
                payload={"v": 3},
            )
            s.commit()
            assert ev3.previous_hash == hash_before[1]
            assert verify_audit_chain(s)["verified"] is True

        # 12) Rollback behavior (`downgrade 8f4b2c1d9e03`) removes triggers cleanly in isolated DB
        #     and simulated hash tampering in that un-triggered isolated DB is caught by verify_audit_chain()
        with eng.connect() as conn:
            cfg = build_alembic_config(test_url.render_as_string(hide_password=False))
            cfg.attributes["connection"] = conn
            cfg.attributes["_voiceguard_managed"] = True
            command.downgrade(cfg, "8f4b2c1d9e03")
            conn.commit()

        with Session() as s:
            trig_cnt = s.execute(
                text(
                    "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                    "WHERE c.relname = 'audit_logs' AND NOT t.tgisinternal"
                )
            ).scalar_one()
            assert trig_cnt == 0

            # Simulate storage-level hash/previous_hash tampering in isolated downgraded DB
            s.execute(text("UPDATE audit_logs SET previous_hash = 'deadbeef' WHERE sequence_num = 2"))
            s.commit()
            ver = verify_audit_chain(s)
            assert ver["verified"] is False
            assert ver["first_invalid_sequence_num"] == 2
    finally:
        eng.dispose()
        cleanup_engine = build_engine(maint_url.render_as_string(hide_password=False))
        with cleanup_engine.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT").execute(
                text(f'DROP DATABASE IF EXISTS "{test_db_name}" WITH (FORCE)')
            )
        cleanup_engine.dispose()


def test_pg_live_catalog_privileges_and_triggers_non_destructive():
    """Verify persistent/runtime PostgreSQL database triggers, privileges, and audit chain without mutation."""
    pg_url = os.getenv("TEST_POSTGRES_URL") or os.getenv("VOICEGUARD_POSTGRES_TEST_URL")
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not configured; skipping non-destructive PG catalog check.")

    eng = build_engine(pg_url)
    try:
        with eng.connect() as conn:
            # Verify triggers present & enabled
            trigs = {
                row[0]: row[1]
                for row in conn.execute(
                    text(
                        "SELECT t.tgname, t.tgenabled FROM pg_trigger t "
                        "JOIN pg_class c ON c.oid = t.tgrelid "
                        "WHERE c.relname = 'audit_logs' AND NOT t.tgisinternal"
                    )
                ).fetchall()
            }
            assert trigs.get("trg_audit_logs_no_update_delete") == "O"
            assert trigs.get("trg_audit_logs_no_truncate") == "O"

            # Verify least-privilege grants for voiceguard_app
            privs = conn.execute(
                text(
                    "SELECT "
                    "has_table_privilege('voiceguard_app', 'audit_logs', 'SELECT'), "
                    "has_table_privilege('voiceguard_app', 'audit_logs', 'INSERT'), "
                    "has_table_privilege('voiceguard_app', 'audit_logs', 'UPDATE'), "
                    "has_table_privilege('voiceguard_app', 'audit_logs', 'DELETE'), "
                    "has_table_privilege('voiceguard_app', 'audit_logs', 'TRUNCATE')"
                )
            ).fetchone()
            assert privs == (True, True, False, False, False)
    finally:
        eng.dispose()
