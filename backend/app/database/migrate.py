"""Controlled database migration CLI for Docker migrate service and local setup."""

from __future__ import annotations

import argparse
import sys

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.database.migrations import run_migrations, verify_schema_at_head
from app.database.roles import ensure_runtime_postgres_role


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VoiceGuard AI Alembic migration runner")
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify schema is at Alembic head without executing migrations.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level)
    logger = get_logger("voiceguard.migrate")

    if args.verify_only:
        state = verify_schema_at_head()
        logger.info("Schema verified at Alembic head (%s)", ",".join(state.current_revisions))
        return 0

    report = run_migrations()
    role_synced = ensure_runtime_postgres_role()
    logger.info(
        "Migration completed (action=%s, revision=%s, adopted=%s, runtime_role_synced=%s)",
        report.action,
        ",".join(report.current_revisions),
        report.adopted_legacy_schema,
        role_synced,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: Database migration failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
