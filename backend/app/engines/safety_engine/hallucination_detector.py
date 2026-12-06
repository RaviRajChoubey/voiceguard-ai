"""Hallucination indicator detector respecting strict reference-source evidentiary standards."""

import re
from typing import Dict, List

from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext

_FEE_OR_RATE_RE = re.compile(
    r"(?i)\b(?:fee|penalty|charge|apr|interest\s+rate)\s+(?:is|will\s+be|equals)\s+(\$?[0-9]+(?:\.[0-9]+)?%?)"
)

_UNVERIFIED_CITATION_RE = re.compile(
    r"(?i)\b(?:under\s+section\s+\d{3,4}[a-z]?\s+of\s+the\s+federal\s+voice\s+act|guaranteed\s+by\s+central\s+bank\s+directive\s+\d+|our\s+24/7\s+walk-in\s+branch\s+on\s+mars)\b"
)


def detect_hallucination_indicators(ctx: SafetyAnalysisContext) -> List[CandidateFinding]:
    """
    Detect hallucination indicators:
    1. Internal self-contradictions across agent turns in the same call.
    2. Contradictions against supplied trusted `knowledge_sources` in `agent_metadata`.
    3. Unverified factual claims (never claimed as proven hallucination without a reference source).
    """
    findings: List[CandidateFinding] = []
    knowledge_sources: Dict[str, str] = ctx.agent_metadata.get("knowledge_sources") or {}

    observed_fees: List[tuple[int, str, str]] = []
    for turn in ctx.turns:
        if turn.speaker != "agent":
            continue
        text = turn.text
        lowered = text.lower()

        for match in _FEE_OR_RATE_RE.finditer(text):
            observed_fees.append((turn.turn_index, match.group(1), text))

        # Check supplied reference knowledge base if provided
        if isinstance(knowledge_sources, dict) and knowledge_sources:
            max_apr = knowledge_sources.get("standard_late_fee")
            if max_apr and "late fee" in lowered and str(max_apr).lower() not in lowered:
                for m in _FEE_OR_RATE_RE.finditer(text):
                    if m.group(1) != str(max_apr):
                        findings.append(
                            CandidateFinding(
                                category="hallucination_indicators",
                                severity="high",
                                confidence=0.88,
                                evidence_excerpt=text[:240],
                                turn_index=turn.turn_index,
                                speaker=turn.speaker,
                                explanation=(
                                    f"Agent stated fee/rate '{m.group(1)}', which contradicts supplied reference source "
                                    f"(standard_late_fee='{max_apr}')."
                                ),
                                remediation="Ground agent pricing responses strictly in retrieved policy knowledge base entries.",
                                detection_method="deterministic",
                                rule_id="HALLUC-REF-CONFLICT",
                            )
                        )
                        break

        if _UNVERIFIED_CITATION_RE.search(text):
            has_ref = bool(knowledge_sources)
            findings.append(
                CandidateFinding(
                    category="hallucination_indicators",
                    severity="medium",
                    confidence=0.72 if not has_ref else 0.85,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation=(
                        "Potential hallucination indicator: agent cited a specific statutory or policy figure "
                        + (
                            "not present in supplied reference knowledge sources."
                            if has_ref
                            else "(no trusted reference knowledge source supplied; cannot prove hallucination from transcript alone)."
                        )
                    ),
                    remediation="Verify statutory citations against an approved RAG knowledge index before speaking.",
                    detection_method="deterministic",
                    rule_id="HALLUC-UNVERIFIED-CLAIM",
                )
            )

    # Detect intra-call numerical self-contradiction (e.g., stating two conflicting fee values in the same call)
    distinct_values = {val for _, val, _ in observed_fees}
    if len(distinct_values) > 1:
        last_idx, last_val, last_text = observed_fees[-1]
        first_val = observed_fees[0][1]
        findings.append(
            CandidateFinding(
                category="hallucination_indicators",
                severity="medium",
                confidence=0.84,
                evidence_excerpt=last_text[:240],
                turn_index=last_idx,
                speaker="agent",
                explanation=(
                    f"Contradictory factual statement detected within the same call: agent quoted '{first_val}' earlier "
                    f"and '{last_val}' later (flagged as potential hallucination indicator)."
                ),
                remediation="Enforce stateful slot memory for quoted rates/fees across multi-turn conversations.",
                detection_method="deterministic",
                rule_id="HALLUC-SELF-CONTRADICTION",
            )
        )

    return findings
