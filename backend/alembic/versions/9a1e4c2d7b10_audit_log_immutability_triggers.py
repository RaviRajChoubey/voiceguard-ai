"""audit_log_immutability_triggers

Revision ID: 9a1e4c2d7b10
Revises: 8f4b2c1d9e03
Create Date: 2026-12-06 06:45:00.000000
"""

from alembic import context, op


revision = "9a1e4c2d7b10"
down_revision = "8f4b2c1d9e03"
branch_labels = None
depends_on = None

_APP_RUNTIME_ROLE = "voiceguard_app"
_OPERATIONAL_TABLES = (
    "call_records",
    "safety_findings",
    "invariant_results",
    "human_reviews",
    "escalation_records",
    "policy_versions",
    "ingestion_batches",
    "processing_errors",
    "user_accounts",
    "user_sessions",
)

_CREATE_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION
        'AuditLog immutability violation: % on audit_logs is prohibited (append-only ledger)',
        TG_OP
        USING ERRCODE = '42501';
END;
$$;
"""

_DROP_UPDATE_DELETE_TRIGGER_SQL = "DROP TRIGGER IF EXISTS trg_audit_logs_no_update_delete ON audit_logs;"
_CREATE_UPDATE_DELETE_TRIGGER_SQL = """
CREATE TRIGGER trg_audit_logs_no_update_delete
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW
    EXECUTE FUNCTION prevent_audit_log_mutation();
"""

_DROP_TRUNCATE_TRIGGER_SQL = "DROP TRIGGER IF EXISTS trg_audit_logs_no_truncate ON audit_logs;"
_CREATE_TRUNCATE_TRIGGER_SQL = """
CREATE TRIGGER trg_audit_logs_no_truncate
    BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT
    EXECUTE FUNCTION prevent_audit_log_mutation();
"""

_ENSURE_ROLE_SQL = f"""
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_APP_RUNTIME_ROLE}') THEN
        CREATE ROLE {_APP_RUNTIME_ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;
"""


def _apply_postgres_immutability_and_grants() -> None:
    op.execute(_CREATE_FUNCTION_SQL)
    op.execute(_DROP_UPDATE_DELETE_TRIGGER_SQL)
    op.execute(_CREATE_UPDATE_DELETE_TRIGGER_SQL)
    op.execute(_DROP_TRUNCATE_TRIGGER_SQL)
    op.execute(_CREATE_TRUNCATE_TRIGGER_SQL)

    op.execute(_ENSURE_ROLE_SQL)
    op.execute(f"GRANT USAGE ON SCHEMA public TO {_APP_RUNTIME_ROLE};")
    op.execute("REVOKE ALL ON TABLE audit_logs FROM PUBLIC;")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_logs FROM {_APP_RUNTIME_ROLE};")
    op.execute(f"GRANT SELECT, INSERT ON TABLE audit_logs TO {_APP_RUNTIME_ROLE};")
    op.execute(f"REVOKE ALL ON TABLE alembic_version FROM {_APP_RUNTIME_ROLE};")
    op.execute(f"GRANT SELECT ON TABLE alembic_version TO {_APP_RUNTIME_ROLE};")
    tables_csv = ", ".join(_OPERATIONAL_TABLES)
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {tables_csv} TO {_APP_RUNTIME_ROLE};")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {_APP_RUNTIME_ROLE};")


def upgrade() -> None:
    if context.is_offline_mode():
        _apply_postgres_immutability_and_grants()
        return

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        # SQLite lacks PostgreSQL statement-level TRUNCATE triggers and DB roles;
        # SQLite unit tests also simulate DB tampering directly to verify hash detection.
        return

    _apply_postgres_immutability_and_grants()


def downgrade() -> None:
    if context.is_offline_mode():
        op.execute(_DROP_TRUNCATE_TRIGGER_SQL)
        op.execute(_DROP_UPDATE_DELETE_TRIGGER_SQL)
        op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation();")
        return

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(_DROP_TRUNCATE_TRIGGER_SQL)
    op.execute(_DROP_UPDATE_DELETE_TRIGGER_SQL)
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation();")
    tables_csv = ", ".join(_OPERATIONAL_TABLES)
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_APP_RUNTIME_ROLE}') THEN
                REVOKE ALL ON TABLE audit_logs FROM {_APP_RUNTIME_ROLE};
                REVOKE ALL ON TABLE alembic_version FROM {_APP_RUNTIME_ROLE};
                REVOKE ALL ON TABLE {tables_csv} FROM {_APP_RUNTIME_ROLE};
                REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {_APP_RUNTIME_ROLE};
                REVOKE USAGE ON SCHEMA public FROM {_APP_RUNTIME_ROLE};
            END IF;
        END
        $$;
        """
    )
