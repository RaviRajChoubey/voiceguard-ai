"""SQLAlchemy declarative base and shared model helpers."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import DeclarativeBase


def generate_uuid() -> str:
    """Return a stringified UUID4 for cross-database portability (Postgres/SQLite)."""
    return str(uuid.uuid4())


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base for all VoiceGuard AI ORM models."""
    pass
