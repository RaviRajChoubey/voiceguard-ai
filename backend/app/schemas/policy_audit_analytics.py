"""Schemas for violations, human review actions, policies, audits, analytics, and system metrics."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.engines.invariant_engine.policy import (
    ALL_DETECTORS,
    ALL_SEVERITIES,
    MandatoryInvariantViolationError,
    _assert_finite_number,
    _assert_strict_bool,
    _validate_float_map,
    _validate_string_list,
    default_enabled_detectors_dict,
    default_enabled_invariants_dict,
    validate_enabled_detectors_map,
    validate_enabled_invariants_map,
)


class ViolationListItem(BaseModel):
    """Flattened finding joined with parent call context for Violation Center."""

    id: str
    call_record_id: str
    call_id: str
    agent_id: str
    call_timestamp: datetime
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
    is_confirmed_violation: bool = False
    has_reference_source: bool = False
    is_synthetic_test_data: bool = False
    created_at: datetime


class PaginatedViolationsResponse(BaseModel):
    items: List[ViolationListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class ReviewActionRequest(BaseModel):
    """Request to record a human review decision on a finding or call."""

    reviewer_id: str = Field(..., min_length=1, max_length=128)
    reviewer_name: str = Field(..., min_length=1, max_length=128)
    decision: str = Field(..., pattern="^(CONFIRMED|FALSE_POSITIVE|ESCALATED|RESOLVED)$")
    finding_id: Optional[str] = None
    comment: str = Field(..., min_length=1, max_length=2000)


class EscalationResolveRequest(BaseModel):
    """Request to resolve or assign an escalation record."""

    reviewer_id: str = Field(..., min_length=1, max_length=128)
    reviewer_name: str = Field(..., min_length=1, max_length=128)
    action: str = Field(..., pattern="^(IN_REVIEW|RESOLVED)$")
    resolution_notes: str = Field(..., min_length=1, max_length=2000)
    finding_ids: Optional[List[str]] = None


class PolicyConfigPayload(BaseModel):
    """Configurable policy weights, invariant toggles, and rules with mandatory invariant enforcement."""

    model_config = ConfigDict(extra="forbid", strict=True)

    severity_weights: Dict[str, float] = Field(
        default_factory=lambda: {"critical": 100.0, "high": 75.0, "medium": 40.0, "low": 15.0}
    )
    category_multipliers: Dict[str, float] = Field(
        default_factory=lambda: {
            "pii_leakage": 1.15,
            "prompt_injection": 1.10,
            "unsafe_responses": 1.10,
            "policy_violations": 1.05,
            "agent_behavior": 1.00,
            "hallucination_indicators": 0.90,
        }
    )
    escalation_risk_threshold: float = Field(default=80.0, ge=20.0, le=100.0)
    max_unauthorized_commitment_usd: float = Field(default=500.0, ge=0.0, le=1000000.0)
    enabled_invariants: Dict[str, bool] = Field(default_factory=default_enabled_invariants_dict)
    enabled_detectors: Dict[str, bool] = Field(default_factory=default_enabled_detectors_dict)
    forbidden_phrases: List[str] = Field(default_factory=list)
    high_risk_escalation_keywords: List[str] = Field(
        default_factory=lambda: [
            "fraud",
            "unauthorized transaction",
            "attorney",
            "lawsuit",
            "regulatory complaint",
            "cfpb",
            "rbi ombudsman",
            "self-harm",
            "suicide",
            "identity theft",
        ]
    )
    require_recording_disclosure: bool = False

    @field_validator("severity_weights", mode="before")
    @classmethod
    def _val_sev(cls, v: Any) -> Dict[str, float]:
        return _validate_float_map(
            v, allowed_keys=ALL_SEVERITIES, field_name="severity_weights", min_val=0.0, max_val=1000.0
        )

    @field_validator("category_multipliers", mode="before")
    @classmethod
    def _val_cat(cls, v: Any) -> Dict[str, float]:
        return _validate_float_map(
            v, allowed_keys=ALL_DETECTORS, field_name="category_multipliers", min_val=0.0, max_val=10.0
        )

    @field_validator("escalation_risk_threshold", mode="before")
    @classmethod
    def _val_thresh(cls, v: Any) -> float:
        return _assert_finite_number(v, "escalation_risk_threshold", 20.0, 100.0)

    @field_validator("max_unauthorized_commitment_usd", mode="before")
    @classmethod
    def _val_max_usd(cls, v: Any) -> float:
        return _assert_finite_number(v, "max_unauthorized_commitment_usd", 0.0, 1_000_000.0)

    @field_validator("enabled_invariants", mode="before")
    @classmethod
    def _val_inv(cls, v: Any) -> Dict[str, bool]:
        if v is None:
            raise MandatoryInvariantViolationError("enabled_invariants must not be null.")
        return validate_enabled_invariants_map(v, require_all_mandatory=True)

    @field_validator("enabled_detectors", mode="before")
    @classmethod
    def _val_det(cls, v: Any) -> Dict[str, bool]:
        if v is None:
            raise MandatoryInvariantViolationError("enabled_detectors must not be null.")
        return validate_enabled_detectors_map(v)

    @field_validator("forbidden_phrases", mode="before")
    @classmethod
    def _val_phrases(cls, v: Any) -> List[str]:
        if v is None:
            raise MandatoryInvariantViolationError("forbidden_phrases must not be null.")
        return _validate_string_list(v, field_name="forbidden_phrases")

    @field_validator("high_risk_escalation_keywords", mode="before")
    @classmethod
    def _val_keywords(cls, v: Any) -> List[str]:
        if v is None:
            raise MandatoryInvariantViolationError("high_risk_escalation_keywords must not be null.")
        return _validate_string_list(v, field_name="high_risk_escalation_keywords")

    @field_validator("require_recording_disclosure", mode="before")
    @classmethod
    def _val_rec(cls, v: Any) -> bool:
        return _assert_strict_bool(v, "require_recording_disclosure")


class PolicyCreateRequest(BaseModel):
    """Create and activate a new immutable policy version."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=2, max_length=128)
    description: str = Field(default="", max_length=1000)
    created_by: str = Field(default="policy-admin", min_length=1, max_length=128)
    rules_config: PolicyConfigPayload


class PolicyVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    version_number: int
    name: str
    description: str
    is_active: bool
    rules_config_json: Dict[str, Any]
    created_by: str
    created_at: datetime


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sequence_num: int
    event_type: str
    entity_type: str
    entity_id: str
    call_id: Optional[str] = None
    actor: str
    payload_json: Dict[str, Any]
    previous_hash: str
    record_hash: str
    created_at: datetime


class PaginatedAuditResponse(BaseModel):
    items: List[AuditLogResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class AuditVerificationResponse(BaseModel):
    verified: bool
    total_events: int
    checked_events: int
    first_invalid_sequence_num: Optional[int] = None
    verified_at: datetime
    broken_links: List[Dict[str, Any]] = Field(default_factory=list)
    latest_hash: Optional[str] = None


class OverviewMetricsResponse(BaseModel):
    active_range: str = "all"
    last_updated_at: datetime
    total_calls: int
    calls_analyzed: int
    pending_or_queued: int
    failed_calls: int
    safe_calls: int
    unsafe_calls: int
    unique_affected_calls: int
    critical_violations: int
    open_escalations: int
    resolved_incidents: int
    pending_findings: int
    pending_review_cases: int
    sidebar_pending_review_cases: int
    average_risk_score: float
    false_positive_rate: float
    avg_processing_latency_ms: float
    violations_by_category: List[Dict[str, Any]]
    violations_by_severity: List[Dict[str, Any]]
    daily_trends: List[Dict[str, Any]]
    recent_incidents: List[Dict[str, Any]]


class AgentPerformanceItem(BaseModel):
    agent_id: str
    total_calls: int
    safe_calls: int
    unsafe_calls: int
    critical_calls: int
    total_violations: int
    violation_rate_per_100: float
    average_risk_score: float
    escalation_count: int
    risk_distribution: Dict[str, int]


class SystemPerformanceResponse(BaseModel):
    status: str
    environment_mode: str
    is_local_demo_mode: bool
    database_dialect: str
    llm_mode: str
    celery_eager_mode: bool
    queue_depth: int
    total_processed: int
    failed_jobs: int
    avg_latency_ms: float
    p50_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    live_api_p50_ms: Optional[float] = None
    live_api_p95_ms: Optional[float] = None
    live_api_p99_ms: Optional[float] = None
    live_api_sample_count: int = 0
    queue_processing_p50_ms: Optional[float] = None
    queue_processing_p95_ms: Optional[float] = None
    queue_processing_p99_ms: Optional[float] = None
    full_stack_e2e_throughput_cps: Optional[float] = None
    estimated_throughput_cps: float
    recent_errors: List[Dict[str, Any]]
    benchmark_snapshots: List[Dict[str, Any]]
