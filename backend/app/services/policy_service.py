"""Policy version management service with concurrency locking and audit rejection tracking."""

import threading
from typing import Any, Dict, Optional

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.engines.invariant_engine.policy import (
    MANDATORY_INVARIANTS,
    MandatoryInvariantViolationError,
    validate_stored_policy_rules,
)
from app.models.policy import PolicyVersion
from app.schemas.policy_audit_analytics import PolicyConfigPayload, PolicyCreateRequest
from app.services.audit_service import append_audit_event

_POLICY_WRITE_LOCK = threading.Lock()


class PolicyValidationError(ValueError):
    """Raised when a policy creation or update violates mandatory invariant governance."""


def default_policy_config() -> dict:
    """Build default enterprise policy configuration from runtime settings with mandatory invariants enforced."""
    settings = get_settings()
    return PolicyConfigPayload(
        escalation_risk_threshold=settings.default_escalation_risk_threshold,
        max_unauthorized_commitment_usd=settings.default_max_financial_commitment_usd,
        enabled_invariants=settings.effective_default_invariants,
    ).model_dump()


def record_rejected_policy_attempt(
    db: Session,
    *,
    event_type: str,
    actor: str,
    reason: str,
    entity_id: str = "policy-validation",
    call_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    """Persist an append-only audit event capturing any rejected policy or invariant bypass attempt."""
    append_audit_event(
        db,
        event_type=event_type,
        entity_type="policy_governance",
        entity_id=entity_id,
        call_id=call_id,
        actor=actor,
        payload={
            "reason": reason[:500],
            **(details or {}),
        },
    )


def get_or_create_active_policy(db: Session) -> PolicyVersion:
    """Return currently active PolicyVersion, seeding v1 if none exists."""
    active = db.execute(
        select(PolicyVersion)
        .where(PolicyVersion.is_active.is_(True))
        .order_by(PolicyVersion.version_number.desc())
        .limit(1)
    ).scalar_one_or_none()
    if active is not None:
        return active

    with _POLICY_WRITE_LOCK:
        active_retry = db.execute(
            select(PolicyVersion)
            .where(PolicyVersion.is_active.is_(True))
            .order_by(PolicyVersion.version_number.desc())
            .limit(1)
        ).scalar_one_or_none()
        if active_retry is not None:
            return active_retry

        v1 = PolicyVersion(
            version_number=1,
            name="VoiceGuard Baseline Enterprise Policy v1",
            description="Default regulatory PII, prompt-injection, financial authority, and escalation invariants.",
            is_active=True,
            rules_config_json=default_policy_config(),
            created_by="system-bootstrap",
        )
        db.add(v1)
        db.flush()
        append_audit_event(
            db,
            event_type="POLICY_VERSION_CREATED",
            entity_type="policy_version",
            entity_id=v1.id,
            actor="system-bootstrap",
            payload={"version_number": 1, "name": v1.name},
        )
        return v1


def create_policy_version(db: Session, req: PolicyCreateRequest) -> PolicyVersion:
    """Create and activate a new immutable policy version while locking concurrency and enforcing invariants."""
    rules_dict = req.rules_config.model_dump()
    try:
        validate_stored_policy_rules(rules_dict)
    except (MandatoryInvariantViolationError, ValidationError) as exc:
        record_rejected_policy_attempt(
            db,
            event_type="POLICY_CHANGE_REJECTED",
            actor=req.created_by,
            reason=str(exc),
            details={"policy_name": req.name},
        )
        db.commit()
        raise PolicyValidationError(str(exc)) from exc

    # Enforce mandatory invariants unconditionally in persisted rules
    for inv_id in MANDATORY_INVARIANTS:
        rules_dict["enabled_invariants"][inv_id] = True

    with _POLICY_WRITE_LOCK:
        dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
        if dialect == "postgresql":
            # Serialize version allocation across processes until transaction commit (ordered before audit lock 84729109).
            db.execute(text("SELECT pg_advisory_xact_lock(84729110)"))
        latest_stmt = select(PolicyVersion).order_by(PolicyVersion.version_number.desc()).limit(1)
        latest = db.execute(latest_stmt).scalar_one_or_none()
        next_version = (latest.version_number + 1) if latest else 1

        # Deactivate prior active policies without mutating historical rules_config_json
        prior_active = db.execute(
            select(PolicyVersion).where(PolicyVersion.is_active.is_(True))
        ).scalars().all()
        for p in prior_active:
            p.is_active = False

        new_policy = PolicyVersion(
            version_number=next_version,
            name=req.name,
            description=req.description,
            is_active=True,
            rules_config_json=rules_dict,
            created_by=req.created_by,
        )
        db.add(new_policy)
        db.flush()

        append_audit_event(
            db,
            event_type="POLICY_VERSION_CREATED",
            entity_type="policy_version",
            entity_id=new_policy.id,
            actor=req.created_by,
            payload={
                "version_number": next_version,
                "name": req.name,
                "escalation_risk_threshold": req.rules_config.escalation_risk_threshold,
                "enabled_invariants": rules_dict["enabled_invariants"],
            },
        )
        db.commit()
        db.refresh(new_policy)
        return new_policy


def list_policies(db: Session) -> list[PolicyVersion]:
    """Return all policy versions ordered newest first."""
    return list(
        db.execute(select(PolicyVersion).order_by(PolicyVersion.version_number.desc()))
        .scalars()
        .all()
    )


def get_policy_by_id(db: Session, policy_id: Optional[str]) -> Optional[PolicyVersion]:
    if not policy_id:
        return None
    return db.execute(select(PolicyVersion).where(PolicyVersion.id == policy_id)).scalar_one_or_none()
