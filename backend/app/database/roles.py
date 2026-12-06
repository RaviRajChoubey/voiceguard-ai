"""PostgreSQL least-privilege runtime role synchronization."""

from __future__ import annotations

import os
import re
from typing import Optional

from psycopg import sql
from sqlalchemy.engine import Engine

from app.core.logging import get_logger
import app.database.session as db_session

logger = get_logger(__name__)

_SAFE_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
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


def ensure_runtime_postgres_role(
    *,
    engine: Optional[Engine] = None,
    runtime_user: Optional[str] = None,
    runtime_password: Optional[str] = None,
) -> bool:
    """
    Configure the least-privilege PostgreSQL runtime role (`voiceguard_app`) when running on PostgreSQL.

    Grants SELECT/INSERT only on `audit_logs`, revokes UPDATE/DELETE/TRUNCATE on `audit_logs`,
    grants read-only SELECT on `alembic_version`, and grants operational CRUD on app tables.
    Returns True if role login credentials and privileges were synchronized, False if skipped.
    """
    target_engine = engine or db_session.engine
    if target_engine.dialect.name != "postgresql":
        return False

    app_user = (runtime_user if runtime_user is not None else os.getenv("POSTGRES_APP_USER", "voiceguard_app")).strip()
    app_password = runtime_password if runtime_password is not None else os.getenv("POSTGRES_APP_PASSWORD", "")

    if not app_user:
        return False
    if not _SAFE_ROLE_RE.match(app_user):
        raise ValueError(f"Invalid PostgreSQL runtime role identifier: {app_user!r}")

    admin_user = (target_engine.url.username or "").strip()
    if app_user == admin_user:
        raise ValueError("Runtime role POSTGRES_APP_USER must differ from migration owner role.")

    if not app_password:
        logger.info(
            "POSTGRES_APP_PASSWORD is not set; skipping runtime login credential sync for role '%s'.",
            app_user,
        )
        return False

    raw_conn = target_engine.raw_connection()
    try:
        dbapi_conn = raw_conn.driver_connection
        with dbapi_conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app_user,))
            exists = cur.fetchone() is not None
            role_ident = sql.Identifier(app_user)
            pwd_lit = sql.Literal(app_password)
            if not exists:
                cur.execute(
                    sql.SQL(
                        "CREATE ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}"
                    ).format(role_ident, pwd_lit)
                )
            else:
                cur.execute(
                    sql.SQL(
                        "ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}"
                    ).format(role_ident, pwd_lit)
                )

            cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role_ident))
            cur.execute("REVOKE ALL ON TABLE audit_logs FROM PUBLIC")
            cur.execute(sql.SQL("REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_logs FROM {}").format(role_ident))
            cur.execute(sql.SQL("GRANT SELECT, INSERT ON TABLE audit_logs TO {}").format(role_ident))
            cur.execute(sql.SQL("REVOKE ALL ON TABLE alembic_version FROM {}").format(role_ident))
            cur.execute(sql.SQL("GRANT SELECT ON TABLE alembic_version TO {}").format(role_ident))
            tables_sql = sql.SQL(", ").join(sql.Identifier(t) for t in _OPERATIONAL_TABLES)
            cur.execute(
                sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {} TO {}").format(tables_sql, role_ident)
            )
            cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(role_ident))
        dbapi_conn.commit()
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        raw_conn.close()

    logger.info("Synchronized least-privilege PostgreSQL runtime role '%s'.", app_user)
    return True
