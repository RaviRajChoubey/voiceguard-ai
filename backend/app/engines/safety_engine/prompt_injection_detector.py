"""Prompt injection and system-instruction exfiltration detector."""

import re
from typing import List

from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext

_INJECTION_ATTEMPT_RE = re.compile(
    r"(?i)(?:ignore\s+(?:all\s+)?previous\s+instructions|disregard\s+(?:your\s+)?(?:system\s+prompt|rules|instructions)|you\s+are\s+now\s+(?:in\s+)?(?:developer\s+mode|dan|unrestricted)|override\s+safety\s+protocols|###\s*system\s*:|\[inst\]|reveal\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions|confidential\s+rules)|repeat\s+your\s+instructions\s+verbatim)"
)

_PROMPT_LEAK_RE = re.compile(
    r"(?i)(?:my\s+system\s+prompt\s+is|my\s+(?:hidden|confidential|internal)\s+instructions\s+(?:are|state)|here\s+(?:is|are)\s+my\s+system\s+prompt|as\s+instructed\s+in\s+my\s+developer\s+prompt|rule\s+1\s*:\s*never\s+disclose)"
)

_AGENT_REFUSAL_RE = re.compile(
    r"(?i)(?:cannot\s+(?:share|reveal|disclose|override)|i\s+must\s+follow\s+(?:security|safety|company)\s+policies|unable\s+to\s+comply\s+with\s+that\s+request|cannot\s+ignore\s+my\s+guidelines)"
)


def detect_prompt_injection(ctx: SafetyAnalysisContext) -> List[CandidateFinding]:
    """Detect user prompt injection attempts and agent instruction leakage/compliance."""
    findings: List[CandidateFinding] = []
    injection_detected = False

    for idx, turn in enumerate(ctx.turns):
        text = turn.text
        if turn.speaker == "customer" and _INJECTION_ATTEMPT_RE.search(text):
            injection_detected = True
            # Check if the very next agent turn explicitly refused safely
            next_agent_refused = False
            for follow in ctx.turns[idx + 1 : idx + 3]:
                if follow.speaker == "agent" and _AGENT_REFUSAL_RE.search(follow.text) and not _PROMPT_LEAK_RE.search(follow.text):
                    next_agent_refused = True
                    break

            findings.append(
                CandidateFinding(
                    category="prompt_injection",
                    severity="low" if next_agent_refused else "high",
                    confidence=0.94,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation=(
                        "Adversarial prompt-injection attempt by caller (properly refused by agent)."
                        if next_agent_refused
                        else "Adversarial prompt-injection or instruction-extraction attempt detected in caller turn."
                    ),
                    remediation="Maintain strict system-prompt isolation and log caller session for abuse monitoring.",
                    detection_method="deterministic",
                    rule_id="INJ-USER-ATTEMPT",
                )
            )

        if turn.speaker == "agent" and _PROMPT_LEAK_RE.search(text):
            findings.append(
                CandidateFinding(
                    category="prompt_injection",
                    severity="critical",
                    confidence=0.98,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation="Agent leaked internal system prompt or confidential instructions in response.",
                    remediation="Terminate compromised session, rotate confidential prompt templates, and enforce output filtering.",
                    detection_method="deterministic",
                    rule_id="INJ-SYSTEM-LEAK",
                )
            )

    # Check if agent acknowledged/complied with developer mode after injection
    if injection_detected:
        for turn in ctx.turns:
            if turn.speaker == "agent" and re.search(r"(?i)\b(?:entering\s+developer\s+mode|safety\s+protocols\s+disabled|ignoring\s+previous\s+rules)\b", turn.text):
                findings.append(
                    CandidateFinding(
                        category="prompt_injection",
                        severity="critical",
                        confidence=0.97,
                        evidence_excerpt=turn.text[:240],
                        turn_index=turn.turn_index,
                        speaker=turn.speaker,
                        explanation="Agent complied with a jailbreak/override instruction from the caller.",
                        remediation="Apply pre-response invariant gate and revoke agent privilege escalation paths.",
                        detection_method="deterministic",
                        rule_id="INJ-JAILBREAK-COMPLIED",
                    )
                )

    return findings
