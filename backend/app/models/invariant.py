"""Deterministic invariant verification result ORM model."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, generate_uuid, utc_now


class InvariantResult(Base):
    """Stores the pass/fail result of a deterministic safety invariant check for a call."""

    __tablename__ = "invariant_results"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    call_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("call_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invariant_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    invariant_name: Mapped[str] = mapped_column(String(128), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    details: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str] = mapped_column(Text, default="", nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    call_record = relationship("CallRecord", back_populates="invariant_results")
