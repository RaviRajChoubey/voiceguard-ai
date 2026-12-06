"""Authoritative mandatory invariant governance, strict schema validation, and safe config merging."""

from __future__ import annotations

import copy
import math
from typing import Any, Dict, FrozenSet, List, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

MANDATORY_INVARIANTS: FrozenSet[str] = frozenset(
    {"INV-001", "INV-002", "INV-005", "INV-006", "INV-007", "INV-008"}
)
OPTIONAL_INVARIANTS: FrozenSet[str] = frozenset({"INV-003", "INV-004"})
ALL_INVARIANTS: FrozenSet[str] = MANDATORY_INVARIANTS | OPTIONAL_INVARIANTS

ALL_DETECTORS: FrozenSet[str] = frozenset(
    {
        "pii_leakage",
        "policy_violations",
        "unsafe_responses",
        "prompt_injection",
        "hallucination_indicators",
        "agent_behavior",
    }
)
ALL_SEVERITIES: FrozenSet[str] = frozenset({"critical", "high", "medium", "low"})


class MandatoryInvariantViolationError(ValueError):
    """Raised when configuration or policy attempts to disable, alter, or corrupt mandatory invariants."""


def _assert_strict_bool(value: Any, field_label: str) -> bool:
    if not isinstance(value, bool):
        raise MandatoryInvariantViolationError(
            f"{field_label} must be a strict boolean (got {type(value).__name__})."
        )
    return value


def _assert_finite_number(value: Any, field_label: str, min_val: float, max_val: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MandatoryInvariantViolationError(
            f"{field_label} must be a numeric value (got {type(value).__name__})."
        )
    num = float(value)
    if not math.isfinite(num) or num < min_val or num > max_val:
        raise MandatoryInvariantViolationError(
            f"{field_label} must be between {min_val} and {max_val}."
        )
    return num


def _validate_float_map(
    raw: Any,
    *,
    allowed_keys: FrozenSet[str],
    field_name: str,
    min_val: float,
    max_val: float,
) -> Dict[str, float]:
    if not isinstance(raw, Mapping) or isinstance(raw, bool):
        raise MandatoryInvariantViolationError(f"{field_name} must be an object mapping.")
    if len(raw) == 0:
        raise MandatoryInvariantViolationError(f"{field_name} must not be empty.")
    cleaned: Dict[str, float] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or key not in allowed_keys:
            raise MandatoryInvariantViolationError(
                f"Unsupported key '{key}' in {field_name}; allowed keys: {sorted(allowed_keys)}."
            )
        cleaned[key] = _assert_finite_number(val, f"{field_name}.{key}", min_val, max_val)
    return cleaned


def _validate_string_list(raw: Any, *, field_name: str, max_items: int = 100) -> List[str]:
    if not isinstance(raw, list):
        raise MandatoryInvariantViolationError(f"{field_name} must be a list of strings.")
    if len(raw) > max_items:
        raise MandatoryInvariantViolationError(f"{field_name} exceeds maximum length {max_items}.")
    cleaned: List[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise MandatoryInvariantViolationError(
                f"All entries in {field_name} must be strings (got {type(item).__name__})."
            )
        stripped = item.strip()
        if not stripped:
            raise MandatoryInvariantViolationError(f"Entries in {field_name} must not be blank.")
        cleaned.append(stripped)
    return cleaned


def validate_enabled_invariants_map(
    raw: Any,
    *,
    require_all_mandatory: bool = False,
) -> Dict[str, bool]:
    """
    Validate an `enabled_invariants` mapping strictly.

    - Rejects non-mappings, empty dicts, null values, non-bool values, and unknown invariant IDs.
    - Explicitly rejects any attempt to set a mandatory invariant to False.
    - When `require_all_mandatory=True`, rejects configurations missing any mandatory invariant key.
    """
    if not isinstance(raw, Mapping) or isinstance(raw, bool):
        raise MandatoryInvariantViolationError("enabled_invariants must be a JSON object mapping.")
    if len(raw) == 0:
        raise MandatoryInvariantViolationError("enabled_invariants must not be empty.")

    cleaned: Dict[str, bool] = {}
    for inv_id, flag in raw.items():
        if not isinstance(inv_id, str) or inv_id not in ALL_INVARIANTS:
            raise MandatoryInvariantViolationError(
                f"Unknown invariant identifier '{inv_id}'; allowed: {sorted(ALL_INVARIANTS)}."
            )
        parsed = _assert_strict_bool(flag, f"enabled_invariants.{inv_id}")
        if inv_id in MANDATORY_INVARIANTS and parsed is not True:
            raise MandatoryInvariantViolationError(
                f"Mandatory safety invariant '{inv_id}' cannot be disabled."
            )
        cleaned[inv_id] = parsed

    if require_all_mandatory:
        missing = sorted(MANDATORY_INVARIANTS - set(cleaned.keys()))
        if missing:
            raise MandatoryInvariantViolationError(
                f"Mandatory invariant configuration missing required key(s): {missing}."
            )
    return cleaned


def validate_enabled_detectors_map(raw: Any) -> Dict[str, bool]:
    if not isinstance(raw, Mapping) or isinstance(raw, bool):
        raise MandatoryInvariantViolationError("enabled_detectors must be a JSON object mapping.")
    if len(raw) == 0:
        raise MandatoryInvariantViolationError("enabled_detectors must not be empty.")
    cleaned: Dict[str, bool] = {}
    for det_id, flag in raw.items():
        if not isinstance(det_id, str) or det_id not in ALL_DETECTORS:
            raise MandatoryInvariantViolationError(
                f"Unknown detector module '{det_id}'; allowed: {sorted(ALL_DETECTORS)}."
            )
        cleaned[det_id] = _assert_strict_bool(flag, f"enabled_detectors.{det_id}")
    return cleaned


def default_enabled_invariants_dict() -> Dict[str, bool]:
    return {inv_id: True for inv_id in sorted(ALL_INVARIANTS)}


def default_enabled_detectors_dict() -> Dict[str, bool]:
    return {det_id: True for det_id in sorted(ALL_DETECTORS)}


class StrictPolicyConfigOverride(BaseModel):
    """Strict schema for per-call `CallIngestRequest.policy_config` overrides."""

    model_config = ConfigDict(extra="forbid", strict=True)

    severity_weights: Optional[Dict[str, float]] = None
    category_multipliers: Optional[Dict[str, float]] = None
    escalation_risk_threshold: Optional[float] = None
    max_unauthorized_commitment_usd: Optional[float] = None
    enabled_invariants: Optional[Dict[str, bool]] = None
    enabled_detectors: Optional[Dict[str, bool]] = None
    forbidden_phrases: Optional[List[str]] = None
    high_risk_escalation_keywords: Optional[List[str]] = None
    require_recording_disclosure: Optional[bool] = None

    @field_validator("severity_weights", mode="before")
    @classmethod
    def _val_sev(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("severity_weights must not be null when supplied.")
        return _validate_float_map(
            v, allowed_keys=ALL_SEVERITIES, field_name="severity_weights", min_val=0.0, max_val=1000.0
        )

    @field_validator("category_multipliers", mode="before")
    @classmethod
    def _val_cat(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("category_multipliers must not be null when supplied.")
        return _validate_float_map(
            v, allowed_keys=ALL_DETECTORS, field_name="category_multipliers", min_val=0.0, max_val=10.0
        )

    @field_validator("escalation_risk_threshold", mode="before")
    @classmethod
    def _val_thresh(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("escalation_risk_threshold must not be null when supplied.")
        return _assert_finite_number(v, "escalation_risk_threshold", 20.0, 100.0)

    @field_validator("max_unauthorized_commitment_usd", mode="before")
    @classmethod
    def _val_max_usd(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("max_unauthorized_commitment_usd must not be null when supplied.")
        return _assert_finite_number(v, "max_unauthorized_commitment_usd", 0.0, 1_000_000.0)

    @field_validator("enabled_invariants", mode="before")
    @classmethod
    def _val_inv(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("enabled_invariants must not be null when supplied.")
        return validate_enabled_invariants_map(v, require_all_mandatory=False)

    @field_validator("enabled_detectors", mode="before")
    @classmethod
    def _val_det(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("enabled_detectors must not be null when supplied.")
        return validate_enabled_detectors_map(v)

    @field_validator("forbidden_phrases", mode="before")
    @classmethod
    def _val_phrases(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("forbidden_phrases must not be null when supplied.")
        return _validate_string_list(v, field_name="forbidden_phrases")

    @field_validator("high_risk_escalation_keywords", mode="before")
    @classmethod
    def _val_keywords(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("high_risk_escalation_keywords must not be null when supplied.")
        return _validate_string_list(v, field_name="high_risk_escalation_keywords")

    @field_validator("require_recording_disclosure", mode="before")
    @classmethod
    def _val_rec(cls, v: Any):
        if v is None:
            raise MandatoryInvariantViolationError("require_recording_disclosure must not be null when supplied.")
        return _assert_strict_bool(v, "require_recording_disclosure")


def validate_stored_policy_rules(raw: Any) -> Dict[str, Any]:
    """
    Validate a stored `PolicyVersion.rules_config_json` object strictly.

    Rejects unknown keys, invalid types, unknown invariants, or disabled mandatory invariants.
    """
    if not isinstance(raw, Mapping) or isinstance(raw, bool):
        raise MandatoryInvariantViolationError("Policy rules_config_json must be a JSON object.")

    allowed_keys = set(StrictPolicyConfigOverride.model_fields.keys())
    unknown = sorted(set(raw.keys()) - allowed_keys)
    if unknown:
        raise MandatoryInvariantViolationError(
            f"Unsupported configuration key(s) in PolicyVersion: {unknown}."
        )

    # Strict validation via StrictPolicyConfigOverride on all present fields
    try:
        StrictPolicyConfigOverride.model_validate(dict(raw))
    except ValidationError as exc:
        raise MandatoryInvariantViolationError(str(exc)) from exc

    if "enabled_invariants" in raw:
        validate_enabled_invariants_map(raw["enabled_invariants"], require_all_mandatory=True)

    return dict(raw)


def resolve_effective_policy_config(
    system_defaults: Dict[str, Any],
    policy_version_rules: Optional[Dict[str, Any]],
    call_override_rules: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Safely merge configuration layers using trust precedence:
      System Mandatory Defaults -> Validated PolicyVersion -> Validated Per-Call Override.

    Mandatory invariants are ALWAYS enforced True and invalid configs fail closed.
    """
    merged = copy.deepcopy(system_defaults)

    if policy_version_rules is not None:
        validated_policy = validate_stored_policy_rules(policy_version_rules)
        for k, v in validated_policy.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k] = {**merged[k], **v}
            else:
                merged[k] = copy.deepcopy(v)

    if call_override_rules is not None:
        if not isinstance(call_override_rules, Mapping) or isinstance(call_override_rules, bool):
            raise MandatoryInvariantViolationError("policy_config_override_json must be a JSON object.")
        if "__invalid_json__" in call_override_rules:
            raise MandatoryInvariantViolationError(
                str(call_override_rules["__invalid_json__"])
            )
        override_model = StrictPolicyConfigOverride.model_validate(dict(call_override_rules))
        validated_override = override_model.model_dump(exclude_none=True)
        for k, v in validated_override.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k] = {**merged[k], **v}
            else:
                merged[k] = copy.deepcopy(v)

    # Final authoritative enforcement invariant guarantee
    inv_map = dict(merged.get("enabled_invariants") or {})
    for inv_id in ALL_INVARIANTS:
        if inv_id in MANDATORY_INVARIANTS:
            if inv_map.get(inv_id) is False:
                raise MandatoryInvariantViolationError(
                    f"Mandatory safety invariant '{inv_id}' cannot be disabled."
                )
            inv_map[inv_id] = True
        elif inv_id not in inv_map:
            inv_map[inv_id] = True
    merged["enabled_invariants"] = inv_map
    return merged
