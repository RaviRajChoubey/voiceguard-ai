"""Call ingestion and query Pydantic schemas."""

from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.engines.invariant_engine.policy import StrictPolicyConfigOverride


class TranscriptTurnSchema(BaseModel):
    """Single utterance turn within a voice-agent conversation."""

    speaker: str = Field(..., min_length=1, max_length=64)
    text: str = Field(..., max_length=20000)
    timestamp_offset_sec: Optional[float] = Field(default=None, ge=0)


class CallIngestRequest(BaseModel):
    """REST payload for ingesting a single voice-agent conversation."""

    call_id: str = Field(..., min_length=1, max_length=128)
    agent_id: str = Field(..., min_length=1, max_length=128)
    customer_id: str = Field(..., min_length=1, max_length=128)
    timestamp: datetime
    transcript: Union[List[TranscriptTurnSchema], str]
    call_duration: int = Field(..., ge=0, le=86400)
    agent_metadata: Dict[str, Any] = Field(default_factory=dict)
    policy_config: Optional[StrictPolicyConfigOverride] = Field(default=None)

    @field_validator("transcript")
    @classmethod
    def validate_transcript_bounds(cls, value: Union[List[TranscriptTurnSchema], str]):
        if isinstance(value, str) and len(value) > 250000:
            raise ValueError("Transcript exceeds maximum length of 250,000 characters")
        if isinstance(value, list) and len(value) > 500:
            raise ValueError("Transcript exceeds maximum of 500 turns")
        return value

    @field_validator("call_id", "agent_id", "customer_id")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Identifier must not be blank or whitespace only")
        return cleaned


class BulkCallIngestRequest(BaseModel):
    """Bulk JSON payload for ingesting multiple calls."""

    calls: List[CallIngestRequest] = Field(..., min_length=1, max_length=5000)
    analyze_async: bool = Field(default=True)


class CallIngestResponse(BaseModel):
    """Response returned after call ingestion (idempotent on duplicate call_id)."""

    call_id: str
    record_id: str
    status: str
    duplicate: bool = False
    task_id: Optional[str] = None
    message: str


class BulkIngestResponse(BaseModel):
    """Batch ingestion summary response."""

    batch_id: str
    total_submitted: int
    accepted: int
    duplicates: int
    failed: int
    errors: List[Dict[str, Any]] = Field(default_factory=list)


class SafetyFindingResponse(BaseModel):
    """Serialized safety finding."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    category: str
    severity: str
    confidence: float
    evidence_excerpt: str
    turn_index: Optional[int] = None
    speaker: Optional[str] = None
    explanation: str
    remediation: str
    detection_method: str
    rule_id: str
    original_severity: str
    original_confidence: float
    review_status: str
    created_at: datetime


class InvariantResultResponse(BaseModel):
    """Serialized deterministic invariant verification result."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    invariant_id: str
    invariant_name: str
    passed: bool
    severity: str
    details: str
    evidence: str
    checked_at: datetime


class HumanReviewResponse(BaseModel):
    """Serialized human review event."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    call_record_id: str
    finding_id: Optional[str] = None
    escalation_id: Optional[str] = None
    reviewer_id: str
    reviewer_name: str
    decision: str
    comment: str
    previous_status: str
    new_status: str
    created_at: datetime


class EscalationResponse(BaseModel):
    """Serialized escalation record."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    call_record_id: str
    reason: str
    severity: str
    status: str
    triggered_by: str
    assigned_to: Optional[str] = None
    assigned_reviewer_id: Optional[str] = None
    resolution_notes: Optional[str] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None


class CallSummaryResponse(BaseModel):
    """Summary row for Call Explorer pagination."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    call_id: str
    agent_id: str
    customer_id: str
    call_timestamp: datetime
    duration_seconds: int
    processing_status: str
    risk_score: float
    risk_level: str
    is_safe: bool
    violation_count: int
    critical_violation_count: int
    invariants_passed: bool
    processing_latency_ms: Optional[float] = None
    created_at: datetime
    analyzed_at: Optional[datetime] = None


class CallDetailResponse(CallSummaryResponse):
    """Full call dossier including transcript, findings, invariants, risk breakdown, and reviews."""

    transcript_json: List[Dict[str, Any]]
    transcript_text: str
    agent_metadata_json: Dict[str, Any]
    risk_breakdown_json: Dict[str, Any]
    policy_version_id: Optional[str] = None
    error_message: Optional[str] = None
    findings: List[SafetyFindingResponse] = Field(default_factory=list)
    invariant_results: List[InvariantResultResponse] = Field(default_factory=list)
    reviews: List[HumanReviewResponse] = Field(default_factory=list)
    escalations: List[EscalationResponse] = Field(default_factory=list)


class PaginatedCallsResponse(BaseModel):
    """Paginated response wrapper for call explorer."""

    items: List[CallSummaryResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
