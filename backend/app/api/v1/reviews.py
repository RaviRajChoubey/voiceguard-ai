"""Human review queue and escalation workflow endpoints with RBAC & object-level ownership."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission, Principal
from app.core.security import require_permission
from app.database.session import get_db
from app.schemas.call import CallDetailResponse, EscalationResponse, HumanReviewResponse
from app.schemas.policy_audit_analytics import EscalationResolveRequest, ReviewActionRequest
from app.services.review_service import (
    DuplicateReviewError,
    EscalationAccessDeniedError,
    InvalidEscalationTransitionError,
    ReviewValidationError,
    assign_escalation,
    get_recent_reviews,
    get_review_queue,
    resolve_escalation,
    submit_review_action,
)

router = APIRouter(
    prefix="/reviews",
    tags=["Human Reviews"],
)


class EscalationAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer_user_id: str = Field(..., min_length=1, max_length=128)


@router.get(
    "/queue",
    response_model=List[CallDetailResponse],
    dependencies=[Depends(rate_limit_dependency("calls_read"))],
)
def list_review_queue(
    limit: int = Query(default=100, ge=1, le=200),
    severity: Optional[str] = Query(default=None),
    review_status: Optional[str] = Query(default="ACTIVE"),
    agent_id: Optional[str] = Query(default=None),
    principal: Principal = Depends(require_permission(Permission.REVIEWS_READ)),
    db: Session = Depends(get_db),
):
    """Return prioritized escalated and high-risk calls within the caller's review scope."""
    calls = get_review_queue(
        db,
        limit=limit,
        severity=severity,
        review_status=review_status,
        agent_id=agent_id,
        principal=principal,
    )
    return [CallDetailResponse.model_validate(c) for c in calls]


@router.get(
    "/history",
    response_model=List[HumanReviewResponse],
    dependencies=[Depends(rate_limit_dependency("calls_read"))],
)
def list_review_history(
    limit: int = Query(default=50, ge=1, le=200),
    _principal: Principal = Depends(require_permission(Permission.REVIEWS_READ)),
    db: Session = Depends(get_db),
):
    """Return immutable chronological log of human reviewer actions."""
    reviews = get_recent_reviews(db, limit=limit)
    return [HumanReviewResponse.model_validate(r) for r in reviews]


@router.post(
    "/calls/{call_record_id}",
    response_model=HumanReviewResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_dependency("review_action"))],
)
def submit_call_review(
    call_record_id: str,
    payload: ReviewActionRequest,
    principal: Principal = Depends(require_permission(Permission.REVIEWS_WRITE)),
    db: Session = Depends(get_db),
):
    """Submit an immutable human review decision while enforcing assignment scope."""
    try:
        review = submit_review_action(db, call_record_id, payload, principal=principal)
        return HumanReviewResponse.model_validate(review)
    except EscalationAccessDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ReviewValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except DuplicateReviewError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database failure while recording review action.",
        ) from exc


@router.post(
    "/escalations/{escalation_id}",
    response_model=EscalationResponse,
    dependencies=[Depends(rate_limit_dependency("review_action"))],
)
def update_escalation(
    escalation_id: str,
    payload: EscalationResolveRequest,
    principal: Principal = Depends(require_permission(Permission.ESCALATIONS_RESOLVE)),
    db: Session = Depends(get_db),
):
    """Update or resolve a critical escalation event within permitted assignment scope."""
    try:
        esc = resolve_escalation(db, escalation_id, payload, principal=principal)
        return EscalationResponse.model_validate(esc)
    except EscalationAccessDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ReviewValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except (InvalidEscalationTransitionError, DuplicateReviewError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database failure while resolving escalation.",
        ) from exc


@router.post(
    "/escalations/{escalation_id}/assign",
    response_model=EscalationResponse,
    dependencies=[Depends(rate_limit_dependency("review_action"))],
)
def assign_escalation_endpoint(
    escalation_id: str,
    payload: EscalationAssignRequest,
    principal: Principal = Depends(require_permission(Permission.ESCALATIONS_ASSIGN)),
    db: Session = Depends(get_db),
):
    """Administrator-only endpoint to assign an escalation to a specific reviewer."""
    try:
        esc = assign_escalation(
            db,
            escalation_id,
            payload.reviewer_user_id.strip(),
            actor=principal.username,
        )
        return EscalationResponse.model_validate(esc)
    except ReviewValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except DuplicateReviewError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database failure while assigning escalation.",
        ) from exc
