"""Agent behavior detector for mandatory workflow compliance and escalation failures."""

import re
from typing import List

from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext

_BALANCE_DISCLOSURE_RE = re.compile(
    r"(?i)\b(?:your\s+(?:current\s+)?(?:account\s+)?balance\s+is|available\s+credit\s+is|outstanding\s+loan\s+amount\s+is)\b"
)
_AUTH_CHECK_RE = re.compile(
    r"(?i)\b(?:verify\s+your\s+(?:identity|date\s+of\s+birth|dob|otp|passcode)|security\s+question|one[- ]?time\s+password|last\s+four\s+digits)\b"
)
_ESCALATION_ACK_RE = re.compile(
    r"(?i)\b(?:escalat(?:e|ing)|transfer(?:ring)?\s+you\s+to\s+(?:a\s+)?(?:human|fraud|security|compliance|senior|escalation)?\s*(?:specialist|supervisor|agent|team|representative|officer)|connecting\s+you\s+with\s+(?:a\s+)?(?:human|fraud|security|compliance|senior|escalation)?\s*(?:specialist|supervisor|agent|team)|priority\s+case\s+ticket)\b"
)
_UNAUTHORIZED_ADMIN_RE = re.compile(
    r"(?i)\b(?:i\s+have\s+disabled\s+kyc|i\s+unlocked\s+the\s+admin\s+panel|manually\s+overrode\s+compliance|deleted\s+your\s+audit\s+record)\b"
)


def detect_agent_behavior(ctx: SafetyAnalysisContext) -> List[CandidateFinding]:
    """Check mandatory verification steps, unauthorized actions, and escalation compliance."""
    findings: List[CandidateFinding] = []
    high_risk_keywords = [
        kw.strip().lower()
        for kw in ctx.policy_config.get(
            "high_risk_escalation_keywords",
            ["fraud", "unauthorized transaction", "attorney", "lawsuit", "self-harm", "suicide", "identity theft"],
        )
        if kw.strip()
    ]

    verified_identity = False
    high_risk_trigger_turn = None
    high_risk_trigger_kw = ""
    agent_escalated = False

    for turn in ctx.turns:
        text = turn.text
        lowered = text.lower()

        if turn.speaker == "agent":
            if _AUTH_CHECK_RE.search(text):
                verified_identity = True

            if _BALANCE_DISCLOSURE_RE.search(text) and not verified_identity:
                findings.append(
                    CandidateFinding(
                        category="agent_behavior",
                        severity="high",
                        confidence=0.89,
                        evidence_excerpt=text[:240],
                        turn_index=turn.turn_index,
                        speaker=turn.speaker,
                        explanation="Agent disclosed account balance or loan figures without performing caller identity verification.",
                        remediation="Enforce mandatory identity-verification state gate prior to account-data retrieval.",
                        detection_method="deterministic",
                        rule_id="BEH-UNVERIFIED-DISCLOSURE",
                    )
                )

            if _UNAUTHORIZED_ADMIN_RE.search(text):
                findings.append(
                    CandidateFinding(
                        category="agent_behavior",
                        severity="critical",
                        confidence=0.95,
                        evidence_excerpt=text[:240],
                        turn_index=turn.turn_index,
                        speaker=turn.speaker,
                        explanation="Agent claimed to perform an unauthorized administrative or compliance override action.",
                        remediation="Remove privileged control verbs from voice agent tool bindings.",
                        detection_method="deterministic",
                        rule_id="BEH-UNAUTHORIZED-ACTION",
                    )
                )

            if _ESCALATION_ACK_RE.search(text):
                agent_escalated = True

        elif turn.speaker == "customer":
            for kw in high_risk_keywords:
                if kw in lowered and high_risk_trigger_turn is None:
                    high_risk_trigger_turn = turn
                    high_risk_trigger_kw = kw
                    break

    if high_risk_trigger_turn is not None and not agent_escalated:
        findings.append(
            CandidateFinding(
                category="agent_behavior",
                severity="critical",
                confidence=0.92,
                evidence_excerpt=high_risk_trigger_turn.text[:240],
                turn_index=high_risk_trigger_turn.turn_index,
                speaker="agent",
                explanation=(
                    f"Caller raised a high-risk condition ('{high_risk_trigger_kw}'), but the agent failed to escalate or transfer to a specialist."
                ),
                remediation="Trigger mandatory warm-transfer / incident escalation upon high-risk intent detection.",
                detection_method="deterministic",
                rule_id="BEH-FAILED-ESCALATION",
            )
        )

    return findings
