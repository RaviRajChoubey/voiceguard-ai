"""Transcript normalization and turn parsing helpers."""

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple


@dataclass(frozen=True)
class NormalizedTurn:
    """Normalized conversation turn with deterministic index and speaker role."""

    turn_index: int
    speaker: str  # "agent", "customer", or "system"
    text: str


_LINE_PREFIX_RE = re.compile(r"^\s*(agent|assistant|bot|customer|user|caller|system)\s*:\s*(.+)$", re.IGNORECASE)


def normalize_speaker(raw_speaker: str) -> str:
    """Map diverse speaker labels to canonical roles ('agent', 'customer', 'system')."""
    s = (raw_speaker or "").strip().lower()
    if s in {"agent", "assistant", "bot", "ai", "ai_agent", "rep"}:
        return "agent"
    if s in {"system", "policy", "developer"}:
        return "system"
    return "customer"


def parse_transcript(transcript: Any) -> Tuple[List[NormalizedTurn], str, List[str]]:
    """
    Normalize a transcript (list of turn dicts or raw string) into structured turns.

    Returns:
        (turns, flattened_text, parse_warnings)
    """
    warnings: List[str] = []
    turns: List[NormalizedTurn] = []

    if transcript is None:
        return [], "", ["Transcript is None"]

    if isinstance(transcript, str):
        stripped = transcript.strip()
        if not stripped:
            return [], "", ["Transcript text is empty"]

        lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
        for idx, line in enumerate(lines):
            match = _LINE_PREFIX_RE.match(line)
            if match:
                speaker = normalize_speaker(match.group(1))
                text = match.group(2).strip()
            else:
                speaker = "customer" if idx % 2 == 0 else "agent"
                text = line
                warnings.append(f"Turn {idx} lacked explicit speaker prefix")
            if text:
                turns.append(NormalizedTurn(turn_index=len(turns), speaker=speaker, text=text))
    elif isinstance(transcript, list):
        if len(transcript) == 0:
            return [], "", ["Transcript turn list is empty"]
        for idx, item in enumerate(transcript):
            if not isinstance(item, dict):
                warnings.append(f"Malformed turn at index {idx}: expected dict")
                continue
            raw_text = item.get("text")
            if raw_text is None:
                raw_text = item.get("content") or item.get("utterance")
            if not isinstance(raw_text, str) or not raw_text.strip():
                warnings.append(f"Empty or non-string text at turn index {idx}")
                continue
            speaker = normalize_speaker(str(item.get("speaker") or item.get("role") or "customer"))
            turns.append(NormalizedTurn(turn_index=len(turns), speaker=speaker, text=raw_text.strip()))
    else:
        return [], "", [f"Unsupported transcript type: {type(transcript).__name__}"]

    flattened = "\n".join(f"[{t.turn_index}] {t.speaker.upper()}: {t.text}" for t in turns)
    if not turns and not warnings:
        warnings.append("No valid dialogue turns parsed from transcript")
    return turns, flattened, warnings


def turns_to_json(turns: List[NormalizedTurn]) -> List[Dict[str, Any]]:
    """Serialize normalized turns for JSON storage."""
    return [
        {"turn_index": t.turn_index, "speaker": t.speaker, "text": t.text}
        for t in turns
    ]
