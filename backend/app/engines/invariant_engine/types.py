"""Data structures for deterministic invariant verification results."""

from dataclasses import dataclass


@dataclass(frozen=True)
class InvariantCheckOutcome:
    """Result of evaluating a single deterministic safety/system invariant."""

    invariant_id: str
    invariant_name: str
    passed: bool
    severity: str  # critical, high, medium
    details: str
    evidence: str = ""
