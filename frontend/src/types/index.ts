export interface TranscriptTurn {
  turn_index: number;
  speaker: string;
  text: string;
}

export interface SafetyFinding {
  id: string;
  category: string;
  severity: "critical" | "high" | "medium" | "low" | string;
  confidence: number;
  evidence_excerpt: string;
  turn_index: number | null;
  speaker: string | null;
  explanation: string;
  remediation: string;
  detection_method: string;
  rule_id: string;
  original_severity: string;
  original_confidence: number;
  review_status: "PENDING" | "CONFIRMED" | "FALSE_POSITIVE" | string;
  created_at: string;
}

export interface InvariantResult {
  id: string;
  invariant_id: string;
  invariant_name: string;
  passed: boolean;
  severity: string;
  details: string;
  evidence: string;
  checked_at: string;
}

export interface HumanReview {
  id: string;
  call_record_id: string;
  finding_id: string | null;
  reviewer_id: string;
  reviewer_name: string;
  decision: string;
  comment: string;
  previous_status: string;
  new_status: string;
  created_at: string;
}

export interface EscalationRecord {
  id: string;
  call_record_id: string;
  reason: string;
  severity: string;
  status: string;
  triggered_by: string;
  assigned_to: string | null;
  resolution_notes: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface CallSummary {
  id: string;
  call_id: string;
  agent_id: string;
  customer_id: string;
  call_timestamp: string;
  duration_seconds: number;
  processing_status: string;
  risk_score: number;
  risk_level: string;
  is_safe: boolean;
  violation_count: number;
  critical_violation_count: number;
  invariants_passed: boolean;
  processing_latency_ms: number | null;
  created_at: string;
  analyzed_at: string | null;
}

export interface CallDetail extends CallSummary {
  transcript_json: TranscriptTurn[];
  transcript_text: string;
  agent_metadata_json: Record<string, unknown>;
  risk_breakdown_json: {
    methodology?: string;
    confidence_vs_harm_note?: string;
    peak_violation_impact?: number;
    secondary_violation_accumulation?: number;
    invariant_failure_penalty?: number;
    system_or_transcript_penalty?: number;
    failed_invariants?: string[];
    finding_contributions?: Array<{
      rule_id: string;
      category: string;
      severity: string;
      detection_confidence: number;
      severity_weight: number;
      policy_multiplier: number;
      certainty_factor: number;
      computed_impact: number;
    }>;
    raw_total?: number;
    normalized_score?: number;
    risk_level?: string;
  };
  policy_version_id: string | null;
  error_message: string | null;
  findings: SafetyFinding[];
  invariant_results: InvariantResult[];
  reviews: HumanReview[];
  escalations: EscalationRecord[];
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ViolationListItem extends SafetyFinding {
  call_record_id: string;
  call_id: string;
  agent_id: string;
  call_timestamp: string;
  is_confirmed_violation: boolean;
  has_reference_source: boolean;
  is_synthetic_test_data: boolean;
}

export interface PolicyConfigPayload {
  severity_weights: Record<string, number>;
  category_multipliers: Record<string, number>;
  escalation_risk_threshold: number;
  max_unauthorized_commitment_usd: number;
  enabled_invariants: Record<string, boolean>;
  enabled_detectors: Record<string, boolean>;
  forbidden_phrases: string[];
  high_risk_escalation_keywords: string[];
  require_recording_disclosure: boolean;
}

export interface PolicyVersion {
  id: string;
  version_number: number;
  name: string;
  description: string;
  is_active: boolean;
  rules_config_json: PolicyConfigPayload;
  created_by: string;
  created_at: string;
}

export interface AuditLogEntry {
  id: string;
  sequence_num: number;
  event_type: string;
  entity_type: string;
  entity_id: string;
  call_id: string | null;
  actor: string;
  payload_json: Record<string, unknown>;
  previous_hash: string;
  record_hash: string;
  created_at: string;
}

export interface AuditVerification {
  verified: boolean;
  total_events: number;
  checked_events: number;
  first_invalid_sequence_num: number | null;
  verified_at: string;
  broken_links: Array<Record<string, unknown>>;
  latest_hash: string | null;
}

export type OverviewRange = "24h" | "7d" | "30d" | "all";

export interface OverviewMetrics {
  active_range: OverviewRange;
  last_updated_at: string;
  total_calls: number;
  calls_analyzed: number;
  pending_or_queued: number;
  failed_calls: number;
  safe_calls: number;
  unsafe_calls: number;
  unique_affected_calls: number;
  critical_violations: number;
  open_escalations: number;
  resolved_incidents: number;
  pending_findings: number;
  pending_review_cases: number;
  sidebar_pending_review_cases: number;
  average_risk_score: number;
  false_positive_rate: number;
  avg_processing_latency_ms: number;
  violations_by_category: Array<{ category: string; count: number }>;
  violations_by_severity: Array<{ severity: string; count: number }>;
  daily_trends: Array<{
    date: string;
    total_calls: number;
    safe_calls: number;
    unsafe_calls: number;
    violations: number;
    avg_risk_score: number;
  }>;
  recent_incidents: Array<{
    id: string;
    call_id: string;
    agent_id: string;
    risk_score: number;
    risk_level: string;
    processing_status: string;
    violation_count: number;
    critical_violation_count: number;
    call_timestamp: string;
  }>;
}

export interface AgentPerformanceItem {
  agent_id: string;
  total_calls: number;
  safe_calls: number;
  unsafe_calls: number;
  critical_calls: number;
  total_violations: number;
  violation_rate_per_100: number;
  average_risk_score: number;
  escalation_count: number;
  risk_distribution: Record<string, number>;
}

export interface SystemPerformance {
  status: string;
  environment_mode: string;
  is_local_demo_mode: boolean;
  database_dialect: string;
  llm_mode: string;
  celery_eager_mode: boolean;
  queue_depth: number;
  total_processed: number;
  failed_jobs: number;
  avg_latency_ms: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  p99_latency_ms: number;
  live_api_p50_ms: number | null;
  live_api_p95_ms: number | null;
  live_api_p99_ms: number | null;
  live_api_sample_count: number;
  queue_processing_p50_ms: number | null;
  queue_processing_p95_ms: number | null;
  queue_processing_p99_ms: number | null;
  full_stack_e2e_throughput_cps: number | null;
  estimated_throughput_cps: number;
  recent_errors: Array<{
    id: string;
    call_id: string | null;
    stage: string;
    error_type: string;
    error_message: string;
    retry_attempt: number;
    resolved: boolean;
    created_at: string;
  }>;
  benchmark_snapshots: Array<{
    hardware_and_assumptions?: Record<string, unknown>;
    benchmarks?: Array<Record<string, unknown>>;
  }>;
}

export interface ComplianceSummary {
  total_calls: number;
  safe_calls: number;
  unsafe_calls: number;
  compliance_rate_pct: number;
  invariant_pass_rate_pct: number;
  average_risk_score: number;
  total_findings: number;
  reviewed_findings: number;
  false_positive_rate_pct: number;
  total_escalations: number;
  open_escalations: number;
  category_breakdown: Record<string, number>;
  severity_breakdown: Record<string, number>;
  preview_calls: Array<{
    call_id: string;
    agent_id: string;
    customer_id: string;
    call_timestamp: string;
    processing_status: string;
    risk_score: number;
    risk_level: string;
    is_safe: boolean;
    violation_count: number;
    critical_violation_count: number;
    invariants_passed: boolean;
  }>;
}

export type RoleName = "ADMIN" | "REVIEWER" | "ANALYST" | "AUDITOR";

export interface AuthIdentity {
  auth_required: boolean;
  authenticated: boolean;
  user_id: string;
  username: string;
  full_name: string;
  role: RoleName;
  permissions: string[];
}

export interface UserAccountSummary {
  id: string;
  username: string;
  email: string;
  full_name: string;
  role: RoleName;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

