"""Call record and ingestion batch ORM models."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, generate_uuid, utc_now


class IngestionBatch(Base):
    """Tracks bulk, CSV, and JSON ingestion batches and processing progress."""

    __tablename__ = "ingestion_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)  # api_bulk, csv, json
    filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    total_records: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    accepted_records: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_records: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_records: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PROCESSING", nullable=False, index=True)
    created_by: Mapped[str] = mapped_column(String(128), default="system", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class CallRecord(Base):
    """Primary auditable record for an ingested autonomous voice-agent conversation."""

    __tablename__ = "call_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    call_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    agent_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    customer_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    call_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    transcript_json: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    transcript_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    agent_metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    policy_config_override_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    policy_version_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("policy_versions.id"), nullable=True, index=True
    )
    batch_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("ingestion_batches.id"), nullable=True, index=True
    )

    processing_status: Mapped[str] = mapped_column(
        String(32), default="INGESTED", nullable=False, index=True
    )  # INGESTED, QUEUED, PROCESSING, COMPLETED, ESCALATED, FAILED
    risk_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False, index=True)
    risk_level: Mapped[str] = mapped_column(String(32), default="Safe", nullable=False, index=True)
    risk_breakdown_json: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_safe: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)

    violation_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    critical_violation_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    invariants_passed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    processing_latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
    analyzed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    findings = relationship("SafetyFinding", back_populates="call_record", cascade="all, delete-orphan")
    invariant_results = relationship("InvariantResult", back_populates="call_record", cascade="all, delete-orphan")
    reviews = relationship("HumanReview", back_populates="call_record", cascade="all, delete-orphan")
    escalations = relationship("EscalationRecord", back_populates="call_record", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_call_agent_status", "agent_id", "processing_status"),
        Index("ix_call_risk_ts", "risk_level", "call_timestamp"),
    )
