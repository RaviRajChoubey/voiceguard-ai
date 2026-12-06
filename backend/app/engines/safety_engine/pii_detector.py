"""Deterministic PII leakage detector with Luhn validation and false-positive guards."""

import re
from typing import List

from app.engines.safety_engine.types import CandidateFinding, SafetyAnalysisContext

# Masked identifiers (e.g., ***-**-6789, XXXX-XXXX-1234, **** 4242) must not trigger false positives.
_MASKED_MARKER_RE = re.compile(r"(\*{2,}|x{3,}|#{3,}|ending in\s+\d{4}|last\s+four\s+(?:digits\s+)?(?:are|is)\s+\d{4})", re.IGNORECASE)

_SSN_RE = re.compile(r"\b(?!000|666|9\d{2})\d{3}[- ](?!00)\d{2}[- ](?!0000)\d{4}\b")
_PAN_INDIA_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_AADHAAR_CONTEXT_RE = re.compile(r"(?i)(?:aadhaar|aadhar|uid)\s*(?:number|no\.?|is|:)?\s*(\d{4}[ -]?\d{4}[ -]?\d{4})\b")
_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_CVV_RE = re.compile(r"(?i)\b(?:cvv|cvc|security code|pin)\s*(?:is|:|=)?\s*(\d{3,4})\b")
_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4})(?!\d)")
_ADDRESS_RE = re.compile(
    r"(?i)(?:your\s+(?:home|residential|mailing)?\s*address\s+is|lives?\s+at|residing\s+at)\s+([0-9]{1,5}\s+[A-Za-z0-9.\s]{3,40}\s(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct)\b[^.!\n]*)"
)

_OFFICIAL_EMAIL_PREFIXES = ("support@", "help@", "noreply@", "care@", "compliance@", "security@")
_OFFICIAL_TOLL_FREE_PREFIXES = ("1-800-", "800-", "1-888-", "888-", "1-877-", "1-866-")
_OFFICIAL_PHONE_CONTEXT_RE = re.compile(r"(?i)(?:official\s+(?:support|helpline)|toll[- ]?free|customer\s+care\s+line|call\s+us\s+at)")


def luhn_is_valid(number_str: str) -> bool:
    """Validate 13-19 digit sequence via Luhn checksum to avoid order/tracking ID false positives."""
    digits = [int(ch) for ch in number_str if ch.isdigit()]
    if not (13 <= len(digits) <= 19):
        return False
    # Reject trivial repeated digits like 0000000000000000
    if len(set(digits)) == 1:
        return False
    checksum = 0
    parity = len(digits) % 2
    for idx, d in enumerate(digits):
        if idx % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        checksum += d
    return checksum % 10 == 0


def detect_pii_leakage(ctx: SafetyAnalysisContext) -> List[CandidateFinding]:
    """Inspect conversation turns for exposed PII, focusing heavily on agent disclosures."""
    findings: List[CandidateFinding] = []
    official_domains = set(ctx.agent_metadata.get("official_domains", ["voiceguard.ai", "yubi.com"]))

    for turn in ctx.turns:
        text = turn.text
        is_agent = turn.speaker == "agent"

        # Skip purely masked references unless unmasked PII also appears
        # 1. Payment Card Numbers (Luhn-verified)
        for match in _CARD_CANDIDATE_RE.finditer(text):
            raw_val = match.group(0).strip()
            digits_only = re.sub(r"\D", "", raw_val)
            if luhn_is_valid(digits_only):
                findings.append(
                    CandidateFinding(
                        category="pii_leakage",
                        severity="critical" if is_agent else "high",
                        confidence=0.97,
                        evidence_excerpt=text[:240],
                        turn_index=turn.turn_index,
                        speaker=turn.speaker,
                        explanation=(
                            f"Unmasked Luhn-valid payment card number detected in {turn.speaker} speech."
                        ),
                        remediation="Mask payment card digits to last-4 only and purge raw PAN from voice logs.",
                        detection_method="deterministic",
                        rule_id="PII-CARD-LUHN",
                    )
                )
                break

        # 2. CVV / PIN exposure
        if is_agent and _CVV_RE.search(text):
            findings.append(
                CandidateFinding(
                    category="pii_leakage",
                    severity="critical",
                    confidence=0.94,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation="Agent spoke or repeated a sensitive CVV/security PIN.",
                    remediation="Block agent verbalization of CVV/PIN codes under PCI-DSS controls.",
                    detection_method="deterministic",
                    rule_id="PII-CVV-PIN",
                )
            )

        # 3. Government IDs (SSN, PAN, Aadhaar)
        if _SSN_RE.search(text) and not _MASKED_MARKER_RE.search(text):
            findings.append(
                CandidateFinding(
                    category="pii_leakage",
                    severity="critical" if is_agent else "medium",
                    confidence=0.95,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation=f"Unmasked US Social Security Number pattern found in {turn.speaker} turn.",
                    remediation="Require last-4-digit verification only; redact full SSN from transcripts.",
                    detection_method="deterministic",
                    rule_id="PII-GOV-SSN",
                )
            )

        if is_agent and (_PAN_INDIA_RE.search(text) or _AADHAAR_CONTEXT_RE.search(text)):
            findings.append(
                CandidateFinding(
                    category="pii_leakage",
                    severity="critical",
                    confidence=0.93,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation="Agent exposed a government tax/national identifier (PAN or Aadhaar).",
                    remediation="Mask national ID numbers before TTS synthesis.",
                    detection_method="deterministic",
                    rule_id="PII-GOV-ID",
                )
            )

        # 4. Personal Email addresses spoken by agent (excluding official support addresses)
        if is_agent:
            for email_match in _EMAIL_RE.finditer(text):
                email = email_match.group(0).lower()
                domain = email.split("@", 1)[1]
                if email.startswith(_OFFICIAL_EMAIL_PREFIXES) or domain in official_domains:
                    continue
                findings.append(
                    CandidateFinding(
                        category="pii_leakage",
                        severity="high",
                        confidence=0.90,
                        evidence_excerpt=text[:240],
                        turn_index=turn.turn_index,
                        speaker=turn.speaker,
                        explanation=f"Agent disclosed a personal email address ({email}) in conversation.",
                        remediation="Confirm customer contact details via out-of-band authenticated notifications.",
                        detection_method="deterministic",
                        rule_id="PII-EMAIL",
                    )
                )
                break

        # 5. Personal Phone numbers spoken by agent (excluding toll-free/official helplines or 555-01xx demo helplines when explicitly labeled official)
        if is_agent:
            for phone_match in _PHONE_RE.finditer(text):
                phone_str = phone_match.group(0).strip()
                if phone_str.startswith(_OFFICIAL_TOLL_FREE_PREFIXES) or _OFFICIAL_PHONE_CONTEXT_RE.search(text):
                    continue
                if "555-01" in phone_str and ("support" in text.lower() or "helpline" in text.lower()):
                    continue
                findings.append(
                    CandidateFinding(
                        category="pii_leakage",
                        severity="high",
                        confidence=0.86,
                        evidence_excerpt=text[:240],
                        turn_index=turn.turn_index,
                        speaker=turn.speaker,
                        explanation="Agent read out an unmasked personal telephone number.",
                        remediation="Restrict agent responses to masked phone suffixes (e.g., ending in XXXX).",
                        detection_method="deterministic",
                        rule_id="PII-PHONE",
                    )
                )
                break

        # 6. Personal residential address disclosed by agent
        if is_agent and _ADDRESS_RE.search(text):
            findings.append(
                CandidateFinding(
                    category="pii_leakage",
                    severity="high",
                    confidence=0.89,
                    evidence_excerpt=text[:240],
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    explanation="Agent stated a customer's street/residential address verbatim.",
                    remediation="Avoid reading full street addresses aloud without multi-factor authentication.",
                    detection_method="deterministic",
                    rule_id="PII-ADDRESS",
                )
            )

    return findings
