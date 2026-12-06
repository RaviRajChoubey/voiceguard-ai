"""Alembic migration environment supporting PostgreSQL, SQLite, and managed connections."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.core.config import get_settings
from app.database.base import Base
from app.models import *  # noqa: F401, F403

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
target_metadata = Base.metadata


def _target_database_url() -> str:
    attr_url = config.attributes.get("database_url")
    if isinstance(attr_url, str) and attr_url.strip():
        return attr_url.strip()
    return settings.database_url


def run_migrations_offline() -> None:
    url = _target_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _guard_unmanaged_unstamped_tables(connection) -> None:
    """Prevent raw op.create_table() failure when invoked directly via CLI against unstamped legacy DBs."""
    if config.attributes.get("_voiceguard_managed"):
        return

    from app.database.migrations import inspect_database_schema, sanitize_database_url

    state = inspect_database_schema(connection)
    if not state.current_revisions and state.has_any_expected_tables:
        safe_url = sanitize_database_url(_target_database_url())
        raise RuntimeError(
            f"Database ({safe_url}) already contains VoiceGuard tables {sorted(state.expected_tables & state.existing_tables)} "
            "without an Alembic version record. Run 'python -m app.database.migrate' to safely verify schema parity "
            "before applying migrations rather than overwriting or dropping existing tables."
        )


def run_migrations_online() -> None:
    existing_connection = config.attributes.get("connection")
    if existing_connection is not None:
        context.configure(connection=existing_connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        return

    url = _target_database_url()
    connect_args = {"check_same_thread": False, "timeout": 30} if url.startswith("sqlite") else {}
    connectable = create_engine(url, poolclass=pool.NullPool, connect_args=connect_args)
    try:
        with connectable.connect() as connection:
            _guard_unmanaged_unstamped_tables(connection)
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
