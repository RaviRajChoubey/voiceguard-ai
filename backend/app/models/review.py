"""Human review and escalation workflow ORM models."""

from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, generate_uuid, utc_now


class HumanReview(Base):
    """Append-only human reviewer decision log preserving original AI findings."""

    __tablename__ = "human_reviews"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    call_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("call_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    finding_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("safety_findings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    escalation_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("escalation_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reviewer_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    reviewer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    decision: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True
    )  # CONFIRMED, FALSE_POSITIVE, ESCALATED, RESOLVED
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    previous_status: Mapped[str] = mapped_column(String(32), nullable=False)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)

    call_record = relationship("CallRecord", back_populates="reviews")

    __table_args__ = (
        Index(
            "uq_human_reviews_escalation_resolved",
            "escalation_id",
            unique=True,
            postgresql_where=text("decision = 'RESOLVED' AND escalation_id IS NOT NULL"),
            sqlite_where=text("decision = 'RESOLVED' AND escalation_id IS NOT NULL"),
        ),
    )


class EscalationRecord(Base):
    """Tracks critical violation escalations and resolution SLAs."""

    __tablename__ = "escalation_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    call_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("call_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="critical", nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(32), default="OPEN", nullable=False, index=True
    )  # OPEN, IN_REVIEW, RESOLVED
    triggered_by: Mapped[str] = mapped_column(String(64), nullable=False)
    assigned_to: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    assigned_reviewer_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    call_record = relationship("CallRecord", back_populates="escalations")

    __table_args__ = (
        CheckConstraint("status IN ('OPEN', 'IN_REVIEW', 'RESOLVED')", name="ck_escalation_status_valid"),
        Index("ix_escalation_call_status", "call_record_id", "status"),
    )
