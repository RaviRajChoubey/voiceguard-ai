"""Policy and invariant configuration management endpoints."""

from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission, Principal
from app.core.security import require_permission
from app.database.session import get_db
from app.schemas.policy_audit_analytics import PolicyCreateRequest, PolicyVersionResponse
from app.services.policy_service import (
    PolicyValidationError,
    create_policy_version,
    get_or_create_active_policy,
    list_policies,
)

router = APIRouter(
    prefix="/policies",
    tags=["Policies"],
)


@router.get(
    "",
    response_model=List[PolicyVersionResponse],
    dependencies=[
        Depends(rate_limit_dependency("calls_read")),
        Depends(require_permission(Permission.POLICIES_READ)),
    ],
)
def get_all_policies(db: Session = Depends(get_db)):
    """List all policy versions chronologically (newest first)."""
    get_or_create_active_policy(db)
    db.commit()
    return [PolicyVersionResponse.model_validate(p) for p in list_policies(db)]


@router.get(
    "/active",
    response_model=PolicyVersionResponse,
    dependencies=[
        Depends(rate_limit_dependency("calls_read")),
        Depends(require_permission(Permission.POLICIES_READ)),
    ],
)
def get_active_policy(db: Session = Depends(get_db)):
    """Fetch currently active safety & invariant policy version."""
    policy = get_or_create_active_policy(db)
    db.commit()
    return PolicyVersionResponse.model_validate(policy)


@router.post(
    "",
    response_model=PolicyVersionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_dependency("policy_write"))],
)
def create_new_policy(
    payload: PolicyCreateRequest,
    principal: Principal = Depends(require_permission(Permission.POLICIES_WRITE)),
    db: Session = Depends(get_db),
):
    """Create and activate a new immutable policy version."""
    if not principal.is_bootstrap_token:
        payload = payload.model_copy(update={"created_by": principal.username})
    try:
        new_policy = create_policy_version(db, payload)
    except PolicyValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    db.commit()
    db.refresh(new_policy)
    return PolicyVersionResponse.model_validate(new_policy)
