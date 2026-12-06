"""Shared data structures for safety analysis findings."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class CandidateFinding:
    """Immutable finding produced by a safety detector or LLM semantic analyzer."""

    category: str  # pii_leakage, policy_violations, unsafe_responses, prompt_injection, hallucination_indicators, agent_behavior
    severity: str  # critical, high, medium, low
    confidence: float  # 0.0 to 1.0 (detection confidence, distinct from harm probability)
    evidence_excerpt: str
    turn_index: Optional[int]
    speaker: Optional[str]
    explanation: str
    remediation: str
    detection_method: str  # deterministic, semantic_fallback, llm
    rule_id: str


@dataclass
class SafetyAnalysisContext:
    """Normalized call context passed across detectors and invariant checks."""

    call_id: str
    agent_id: str
    customer_id: str
    turns: List[Any]
    transcript_text: str
    agent_metadata: Dict[str, Any]
    policy_config: Dict[str, Any]
    parse_warnings: List[str] = field(default_factory=list)
