"""Policy version configuration ORM model with immutable mandatory invariant guards."""

from datetime import datetime
from typing import Any, Dict

from sqlalchemy import Boolean, DateTime, Integer, JSON, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, generate_uuid, utc_now
from app.engines.invariant_engine.policy import validate_stored_policy_rules


class PolicyVersion(Base):
    """Immutable versioned safety policy & invariant configuration snapshot."""

    __tablename__ = "policy_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    version_number: Mapped[int] = mapped_column(Integer, unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    rules_config_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str] = mapped_column(String(128), default="system", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


@event.listens_for(PolicyVersion, "before_insert")
@event.listens_for(PolicyVersion, "before_update")
def _enforce_policy_version_invariants(_mapper, _connection, target: PolicyVersion) -> None:
    """Prevent ORM inserts/updates from weakening mandatory invariants or persisting invalid config."""
    validate_stored_policy_rules(target.rules_config_json)
