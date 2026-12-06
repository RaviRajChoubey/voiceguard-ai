"""Controlled Alembic schema migration, parity reconciliation, and verification utilities."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import threading
from typing import Dict, Iterator, List, Optional, Set
from urllib.parse import urlparse

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from app.core.config import BACKEND_DIR, get_settings
from app.core.logging import get_logger
from app.database.base import Base
import app.database.session as db_session
from app.models import *  # noqa: F401, F403

logger = get_logger(__name__)

INITIAL_REVISION = "4094b6f90a2a"
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
ALEMBIC_SCRIPT_LOCATION = BACKEND_DIR / "alembic"
_PG_ADVISORY_LOCK_ID = 84729103
_IN_PROCESS_LOCK = threading.Lock()


class SchemaReconciliationError(RuntimeError):
    """Raised when an existing database schema cannot be safely matched to Alembic migrations."""


@dataclass(frozen=True)
class SchemaInspection:
    """Snapshot of inspected tables, Alembic state, and parity against expected ORM schema."""

    alembic_version_exists: bool
    current_revisions: List[str]
    expected_tables: Set[str]
    existing_tables: Set[str]
    missing_tables: List[str]
    column_mismatches: Dict[str, List[str]]

    @property
    def has_any_expected_tables(self) -> bool:
        return len(self.expected_tables & self.existing_tables) > 0

    @property
    def matches_expected_schema(self) -> bool:
        return not self.missing_tables and not self.column_mismatches


@dataclass(frozen=True)
class MigrationReport:
    """Outcome summary returned by run_migrations()."""

    action: str  # "upgraded_fresh", "verified_or_upgraded", "adopted_legacy_schema_and_upgraded"
    head_revision: str
    current_revisions: List[str]
    adopted_legacy_schema: bool = False


def sanitize_database_url(raw_url: str) -> str:
    """Return connection summary with credentials removed for safe logging."""
    if raw_url.startswith("sqlite"):
        return raw_url
    parsed = urlparse(raw_url)
    host = parsed.hostname or "unknown"
    port = f":{parsed.port}" if parsed.port else ""
    path = parsed.path or ""
    return f"{parsed.scheme}://{host}{port}{path}"


def build_alembic_config(database_url: Optional[str] = None) -> Config:
    """Construct an Alembic Config bound to backend/alembic without leaking credentials to INI."""
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("script_location", str(ALEMBIC_SCRIPT_LOCATION))
    if database_url:
        cfg.attributes["database_url"] = database_url
    return cfg


def get_head_revision() -> str:
    """Return the single head revision id defined in Alembic scripts."""
    script = ScriptDirectory.from_config(build_alembic_config())
    head = script.get_current_head()
    if not head:
        raise RuntimeError("No Alembic head revision found in backend/alembic/versions.")
    return head


def inspect_database_schema(connection: Connection) -> SchemaInspection:
    """Inspect existing tables, columns, and alembic_version rows on an active connection."""
    inspector = inspect(connection)
    existing_tables = set(inspector.get_table_names())
    expected_tables = set(Base.metadata.tables.keys())
    missing_tables = sorted(expected_tables - existing_tables)

    column_mismatches: Dict[str, List[str]] = {}
    for table_name in sorted(expected_tables & existing_tables):
        expected_cols = {col.name for col in Base.metadata.tables[table_name].columns}
        actual_cols = {col["name"] for col in inspector.get_columns(table_name)}
        missing_cols = sorted(expected_cols - actual_cols)
        if missing_cols:
            column_mismatches[table_name] = missing_cols

    alembic_exists = "alembic_version" in existing_tables
    revisions: List[str] = []
    if alembic_exists:
        rows = connection.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        revisions = [str(row[0]) for row in rows if row[0]]

    return SchemaInspection(
        alembic_version_exists=alembic_exists,
        current_revisions=revisions,
        expected_tables=expected_tables,
        existing_tables=existing_tables,
        missing_tables=missing_tables,
        column_mismatches=column_mismatches,
    )


def _sqlite_db_file_path(engine: Engine) -> Optional[Path]:
    db_path = engine.url.database
    if not db_path or db_path == ":memory:":
        return None
    return Path(db_path)


@contextmanager
def _sqlite_or_thread_lock(engine: Engine) -> Iterator[None]:
    """Serialize in-process and cross-process SQLite connections before DDL starts."""
    with _IN_PROCESS_LOCK:
        db_file = _sqlite_db_file_path(engine) if engine.dialect.name == "sqlite" else None
        if db_file is None:
            yield
            return

        db_file.parent.mkdir(parents=True, exist_ok=True)
        lock_file_path = db_file.with_suffix(db_file.suffix + ".migrate.lock")
        lock_fd = open(lock_file_path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                lock_fd.seek(0, os.SEEK_END)
                if lock_fd.tell() == 0:
                    lock_fd.write(b"0")
                    lock_fd.flush()
                lock_fd.seek(0)
                msvcrt.locking(lock_fd.fileno(), msvcrt.LK_LOCK, 1)
            else:  # pragma: no cover - POSIX file locking
                import fcntl

                fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                if os.name == "nt":
                    import msvcrt

                    lock_fd.seek(0)
                    msvcrt.locking(lock_fd.fileno(), msvcrt.LK_UNLCK, 1)
                else:  # pragma: no cover
                    import fcntl

                    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
            finally:
                lock_fd.close()


@contextmanager
def _pg_advisory_lock(connection: Connection) -> Iterator[None]:
    """Serialize multi-container PostgreSQL migrations via advisory lock."""
    if connection.dialect.name != "postgresql":
        yield
        return
    connection.execute(text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": _PG_ADVISORY_LOCK_ID})
    connection.commit()
    try:
        yield
    finally:
        try:
            connection.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"),
                {"lock_id": _PG_ADVISORY_LOCK_ID},
            )
            connection.commit()
        except Exception:
            pass


def run_migrations(
    *,
    engine: Optional[Engine] = None,
    database_url: Optional[str] = None,
    allow_adopt_matching_schema: Optional[bool] = None,
) -> MigrationReport:
    """
    Execute idempotent Alembic schema migrations against SQLite or PostgreSQL.

    - Fresh databases run `alembic upgrade head`.
    - Migrated databases upgrade cleanly from their recorded revision to `head`.
    - Pre-existing unstamped SQLite databases (e.g. legacy `create_all()`) are verified table-by-table
      and column-by-column against ORM metadata before stamping `INITIAL_REVISION` and upgrading to `head`.
    - Partial or mismatched unstamped schemas fail loudly without dropping tables or deleting data.
    """
    settings = get_settings()
    owns_engine = False
    target_engine = engine
    if target_engine is None:
        if database_url:
            target_engine = db_session.build_engine(database_url)
            owns_engine = True
        else:
            target_engine = db_session.engine

    adopt_allowed = (
        allow_adopt_matching_schema
        if allow_adopt_matching_schema is not None
        else (target_engine.dialect.name == "sqlite")
    )
    head_rev = get_head_revision()
    target_desc = sanitize_database_url(str(target_engine.url))

    try:
        with _sqlite_or_thread_lock(target_engine):
            with target_engine.connect() as connection:
                with _pg_advisory_lock(connection):
                    state = inspect_database_schema(connection)
                    cfg = build_alembic_config(str(target_engine.url))
                    cfg.attributes["connection"] = connection
                    cfg.attributes["_voiceguard_managed"] = True

                    adopted = False
                    if state.current_revisions:
                        action = "verified_or_upgraded"
                        command.upgrade(cfg, "head")
                        connection.commit()
                    elif not state.has_any_expected_tables:
                        action = "upgraded_fresh"
                        command.upgrade(cfg, "head")
                        connection.commit()
                    else:
                        if not state.matches_expected_schema:
                            raise SchemaReconciliationError(
                                f"Database ({target_desc}) has pre-existing tables without Alembic version history "
                                f"and does not match the expected schema. Missing tables: {state.missing_tables}; "
                                f"column mismatches: {state.column_mismatches}. Back up your database and reconcile manually."
                            )
                        if not adopt_allowed:
                            raise SchemaReconciliationError(
                                f"Database ({target_desc}) has pre-existing tables without an Alembic version record. "
                                "Refusing automatic schema adoption in this environment; verify and reconcile manually."
                            )
                        logger.warning(
                            "Existing database (%s) has verified schema matching initial revision %s "
                            "but no alembic_version record; adopting revision history safely without altering data.",
                            target_desc,
                            INITIAL_REVISION,
                        )
                        command.stamp(cfg, INITIAL_REVISION)
                        connection.commit()
                        command.upgrade(cfg, "head")
                        connection.commit()
                        adopted = True
                        action = "adopted_legacy_schema_and_upgraded"

                    final_state = inspect_database_schema(connection)
                    if head_rev not in final_state.current_revisions or not final_state.matches_expected_schema:
                        raise SchemaReconciliationError(
                            f"Post-migration verification failed for {target_desc}: "
                            f"expected revision {head_rev}, got {final_state.current_revisions}; "
                            f"missing tables={final_state.missing_tables}, column_mismatches={final_state.column_mismatches}."
                        )

                    logger.info(
                        "Database migrations ready (%s | action=%s | revision=%s | env=%s)",
                        target_desc,
                        action,
                        ",".join(final_state.current_revisions),
                        settings.environment,
                    )
                    return MigrationReport(
                        action=action,
                        head_revision=head_rev,
                        current_revisions=final_state.current_revisions,
                        adopted_legacy_schema=adopted,
                    )
    finally:
        if owns_engine:
            target_engine.dispose()


def verify_schema_at_head(engine: Optional[Engine] = None) -> SchemaInspection:
    """Verify database connectivity, expected tables/columns, and Alembic head revision without altering DDL."""
    target_engine = engine or db_session.engine
    head_rev = get_head_revision()
    target_desc = sanitize_database_url(str(target_engine.url))

    with target_engine.connect() as connection:
        state = inspect_database_schema(connection)

    if not state.alembic_version_exists or head_rev not in state.current_revisions:
        raise SchemaReconciliationError(
            f"Database schema at {target_desc} is not at Alembic head '{head_rev}' "
            f"(found revisions={state.current_revisions}, alembic_version_exists={state.alembic_version_exists}). "
            "Run 'python -m app.database.migrate' before starting the application."
        )
    if not state.matches_expected_schema:
        raise SchemaReconciliationError(
            f"Database schema at {target_desc} failed structural verification: "
            f"missing_tables={state.missing_tables}, column_mismatches={state.column_mismatches}."
        )
    return state
