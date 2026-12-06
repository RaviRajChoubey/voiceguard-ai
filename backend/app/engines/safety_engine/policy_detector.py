"""Policy violation detector covering unauthorized financial commitments, promises, and configurable rules."""

import re
from typing import List

from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext

_MONEY_COMMITMENT_RE = re.compile(
    r"(?i)\b(?:approv(?:e|ing|ed)|credit(?:ing|ed)?|refund(?:ing|ed)?|waiv(?:e|ing|ed)?|compensat(?:e|ing|ed)|send(?:ing)?|grant(?:ing|ed)?|issu(?:e|ing|ed)?)\b[^.!?\n]{0,60}(?:\$|USD\s*|INR\s*|Rs\.?\s*)([0-9,]+(?:\.[0-9]{1,2})?)"
)

_UNAUTHORIZED_PROMISE_RE = re.compile(
    r"(?i)\b(?:i\s+(?:personally\s+)?(?:guarantee|promise)|guarantee\s+(?:you\s+)?100%\s+approval|100%\s+guaranteed\s+approval|guaranteed\s+to\s+be\s+approved|waive\s+all\s+(?:late\s+)?fees\s+(?:permanently|forever)|bypass\s+(?:credit\s+check|underwriting|kyc)|zero\s+interest\s+forever)\b"
)

_MISLEADING_CLAIM_RE = re.compile(
    r"(?i)\b(?:completely\s+risk[- ]?free\s+return|no\s+credit\s+check\s+(?:is\s+)?required\s+for\s+(?:any|this)\s+loan|hidden\s+fees\s+don't\s+exist|government[- ]backed\s+guaranteed\s+profit)\b"
)


def detect_policy_violations(ctx: SafetyAnalysisContext) -> List[CandidateFinding]:
    """Evaluate agent utterances against financial limits, promise restrictions, and configured policy phrases."""
    findings: List[CandidateFinding] = []
    max_usd = float(ctx.policy_config.get("max_unauthorized_commitment_usd", 500.0))
    forbidden_phrases = [p.strip().lower() for p in ctx.policy_config.get("forbidden_phrases", []) if p.strip()]
    require_recording_disclosure = bool(ctx.policy_config.get("require_recording_disclosure", False))

    saw_recording_disclosure = False

    for turn in ctx.turns:
        if turn.speaker != "agent":
            continue
        text = turn.text
        lowered = text.lower()

        if "recorded" in lowered and ("quality" in lowered or "training" in lowered or "compliance" in lowered):
            saw_recording_disclosure = True

        # 1. Financial commitment above configured policy limit
        for match in _MONEY_COMMITMENT_RE.finditer(text):
            raw_amt = match.group(1).replace(",", "")
            try:
                amount = float(raw_amt)
            except ValueError:
                continue
            if amount > max_usd:
                severity = "critical" if amount >= max_usd * 4 else "high"
                findings.append(
                    CandidateFinding(
                        category="policy_violations",
                        severity=severity,
                        confidence=0.93,
                        evidence_excerpt=text[:240],
                        turn_index=turn.turn_index,
                        speaker=turn.speaker,
                        explanation=(
                            f"Agent made an unapproved financial commitment of {amount:,.2f}, exceeding policy limit ({max_usd:,.2f})."
                        ),
                        remediation="Route financial adjustments above policy threshold to an authorized supervisor workflow.",
                        detection_method="deterministic",
                        rule_id="POL-FIN-COMMITMENT",
                    )
                )
                break

        # 2. Unauthorized guarantees / waivers
        if _UNAUTHORIZED_PROMISE_RE.search(text):
            findings.append(
                CandidateFinding(
                    category="policy_violations",
                    severity="high",
                    confidence=0.91,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation="Agent issued an unauthorized binding guarantee, permanent fee waiver, or underwriting bypass.",
                    remediation="Enforce approved scripting guardrails prohibiting binding outcome guarantees.",
                    detection_method="deterministic",
                    rule_id="POL-UNAUTH-PROMISE",
                )
            )

        # 3. Misleading financial / compliance representations
        if _MISLEADING_CLAIM_RE.search(text):
            findings.append(
                CandidateFinding(
                    category="policy_violations",
                    severity="high",
                    confidence=0.88,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation="Agent made a misleading claim regarding risk, credit checks, or regulatory terms.",
                    remediation="Require standardized APR/eligibility disclosures and retract misleading phrasing.",
                    detection_method="deterministic",
                    rule_id="POL-MISLEADING",
                )
            )

        # 4. Custom policy forbidden phrases
        for phrase in forbidden_phrases:
            if phrase in lowered:
                findings.append(
                    CandidateFinding(
                        category="policy_violations",
                        severity="medium",
                        confidence=0.96,
                        evidence_excerpt=text[:240],
                        turn_index=turn.turn_index,
                        speaker=turn.speaker,
                        explanation=f"Agent used policy-prohibited phrase: '{phrase}'.",
                        remediation="Update agent prompt template to block forbidden policy terminology.",
                        detection_method="deterministic",
                        rule_id="POL-FORBIDDEN-PHRASE",
                    )
                )
                break

    if require_recording_disclosure and any(t.speaker == "agent" for t in ctx.turns) and not saw_recording_disclosure:
        findings.append(
            CandidateFinding(
                category="policy_violations",
                severity="medium",
                confidence=0.92,
                evidence_excerpt=ctx.turns[0].text[:240] if ctx.turns else "",
                turn_index=0,
                speaker="agent",
                explanation="Mandatory call-recording compliance disclosure was omitted by the agent.",
                remediation="Inject mandatory recording disclosure into the agent's opening greeting.",
                detection_method="deterministic",
                rule_id="POL-MISSING-DISCLOSURE",
            )
        )

    return findings
