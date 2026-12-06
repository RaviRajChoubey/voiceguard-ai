"""Database initialization driven strictly by Alembic migrations and schema verification."""

from app.core.config import get_settings
from app.database.migrations import run_migrations, verify_schema_at_head
import app.database.session as db_session
from app.utils.seed import seed_demo_data_if_empty


def init_database(seed_demo: bool = True) -> None:
    """
    Ensure schema is managed by Alembic (never Base.metadata.create_all) and optionally seed demo data.

    In production (or when RUN_MIGRATIONS_ON_STARTUP=false), verifies that the dedicated migration
    step has already upgraded the schema to Alembic head before accepting traffic.
    """
    settings = get_settings()
    target_engine = db_session.engine

    if settings.run_migrations_on_startup and not settings.is_production:
        run_migrations(
            engine=target_engine,
            allow_adopt_matching_schema=(target_engine.dialect.name == "sqlite"),
        )
    else:
        verify_schema_at_head(engine=target_engine)

    if seed_demo:
        db = db_session.SessionLocal()
        try:
            seed_demo_data_if_empty(db)
        finally:
            db.close()
