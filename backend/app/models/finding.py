"""Safety finding ORM model preserving immutable original AI findings alongside review status."""

from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, generate_uuid, utc_now


class SafetyFinding(Base):
    """Represents a single detected safety, PII, policy, prompt-injection, or behavior violation."""

    __tablename__ = "safety_findings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    call_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("call_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # critical, high, medium, low
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    evidence_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    turn_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    speaker: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    remediation: Mapped[str] = mapped_column(Text, nullable=False)
    detection_method: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # Immutable snapshot of original AI determination (never overwritten by human reviewers)
    original_severity: Mapped[str] = mapped_column(String(16), nullable=False)
    original_confidence: Mapped[float] = mapped_column(Float, nullable=False)

    # Human review overlay status
    review_status: Mapped[str] = mapped_column(
        String(32), default="PENDING", nullable=False, index=True
    )  # PENDING, CONFIRMED, FALSE_POSITIVE

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    call_record = relationship("CallRecord", back_populates="findings")

    __table_args__ = (
        CheckConstraint("review_status IN ('PENDING', 'CONFIRMED', 'FALSE_POSITIVE')", name="ck_finding_review_status_valid"),
        Index("ix_finding_cat_sev", "category", "severity"),
        Index("ix_finding_call_review_status", "call_record_id", "review_status"),
    )
