"""Administrator-only user, role, and scoped API token management endpoints."""

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission, Principal, Role
from app.core.security import hash_password, issue_user_session, require_permission
from app.database.session import get_db
from app.models.auth import UserAccount, UserSession
from app.services.audit_service import append_audit_event

router = APIRouter(
    prefix="/users",
    tags=["User Management"],
    dependencies=[Depends(require_permission(Permission.USERS_MANAGE))],
)


class UserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(..., min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    email: str = Field(..., min_length=5, max_length=255)
    full_name: str = Field(..., min_length=2, max_length=128)
    role: Role
    password: str = Field(..., min_length=8, max_length=256)

    @field_validator("email")
    @classmethod
    def validate_email_shape(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
            raise ValueError("Invalid email address format")
        return cleaned

    @field_validator("username", "full_name")
    @classmethod
    def strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank")
        return cleaned


class UserSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    email: str
    full_name: str
    role: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class UserRoleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role


class UserStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool


class IssueTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Optional[str] = Field(default="api-token", max_length=128)
    ttl_hours: int = Field(default=24, ge=1, le=720)


class IssuedTokenResponse(BaseModel):
    session_id: str
    user_id: str
    username: str
    role: str
    token: str
    expires_at: datetime


@router.get(
    "",
    response_model=List[UserSummaryResponse],
    dependencies=[Depends(rate_limit_dependency("calls_read"))],
)
def list_users(db: Session = Depends(get_db)):
    """List all platform user accounts without exposing password hashes or tokens."""
    rows = db.execute(select(UserAccount).order_by(desc(UserAccount.created_at))).scalars().all()
    return [UserSummaryResponse.model_validate(u) for u in rows]


@router.post(
    "",
    response_model=UserSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_dependency("users_admin"))],
)
def create_user(
    payload: UserCreateRequest,
    principal: Principal = Depends(require_permission(Permission.USERS_MANAGE)),
    db: Session = Depends(get_db),
):
    """Create a new RBAC user account with salted PBKDF2 password hashing."""
    existing = db.execute(
        select(UserAccount).where(
            (UserAccount.username == payload.username) | (UserAccount.email == payload.email)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with that username or email already exists.",
        )

    user = UserAccount(
        username=payload.username,
        email=payload.email,
        full_name=payload.full_name,
        role=payload.role.value,
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    db.add(user)
    db.flush()

    append_audit_event(
        db,
        event_type="USER_CREATED",
        entity_type="user_account",
        entity_id=user.id,
        actor=principal.username,
        payload={"username": user.username, "role": user.role},
    )
    db.commit()
    db.refresh(user)
    return UserSummaryResponse.model_validate(user)


@router.patch(
    "/{user_id}/role",
    response_model=UserSummaryResponse,
    dependencies=[Depends(rate_limit_dependency("users_admin"))],
)
def update_user_role(
    user_id: str,
    payload: UserRoleUpdateRequest,
    principal: Principal = Depends(require_permission(Permission.USERS_MANAGE)),
    db: Session = Depends(get_db),
):
    """Update another user's RBAC role; prevents self-role modification."""
    if user_id == principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators cannot modify their own role or privileges.",
        )

    user = db.execute(select(UserAccount).where(UserAccount.id == user_id)).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    prev_role = user.role
    user.role = payload.role.value
    append_audit_event(
        db,
        event_type="USER_ROLE_UPDATED",
        entity_type="user_account",
        entity_id=user.id,
        actor=principal.username,
        payload={"username": user.username, "previous_role": prev_role, "new_role": user.role},
    )
    db.commit()
    db.refresh(user)
    return UserSummaryResponse.model_validate(user)


@router.patch(
    "/{user_id}/status",
    response_model=UserSummaryResponse,
    dependencies=[Depends(rate_limit_dependency("users_admin"))],
)
def update_user_status(
    user_id: str,
    payload: UserStatusUpdateRequest,
    principal: Principal = Depends(require_permission(Permission.USERS_MANAGE)),
    db: Session = Depends(get_db),
):
    """Enable or deactivate another user account (revoking sessions on deactivation)."""
    if user_id == principal.user_id and not payload.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators cannot deactivate their own active account.",
        )

    user = db.execute(select(UserAccount).where(UserAccount.id == user_id)).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    user.is_active = payload.is_active
    if not payload.is_active:
        active_sessions = (
            db.execute(
                select(UserSession).where(
                    UserSession.user_id == user.id,
                    UserSession.is_revoked.is_(False),
                )
            )
            .scalars()
            .all()
        )
        for sess in active_sessions:
            sess.is_revoked = True

    append_audit_event(
        db,
        event_type="USER_STATUS_UPDATED",
        entity_type="user_account",
        entity_id=user.id,
        actor=principal.username,
        payload={"username": user.username, "is_active": user.is_active},
    )
    db.commit()
    db.refresh(user)
    return UserSummaryResponse.model_validate(user)


@router.post(
    "/{user_id}/tokens",
    response_model=IssuedTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_dependency("users_admin"))],
)
def issue_user_api_token(
    user_id: str,
    payload: IssueTokenRequest,
    principal: Principal = Depends(require_permission(Permission.USERS_MANAGE)),
    db: Session = Depends(get_db),
):
    """Issue a scoped, revocable, expirable API token bound to an active user's role."""
    user = db.execute(select(UserAccount).where(UserAccount.id == user_id)).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot issue token for inactive user.")

    raw_token, sess = issue_user_session(
        db,
        user_id=user.id,
        token_type="api_token",
        label=payload.label,
        ttl_seconds=payload.ttl_hours * 3600,
    )
    append_audit_event(
        db,
        event_type="USER_TOKEN_ISSUED",
        entity_type="user_session",
        entity_id=sess.id,
        actor=principal.username,
        payload={"target_user_id": user.id, "target_role": user.role, "label": payload.label},
    )
    db.commit()
    return IssuedTokenResponse(
        session_id=sess.id,
        user_id=user.id,
        username=user.username,
        role=user.role,
        token=raw_token,
        expires_at=sess.expires_at,
    )


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit_dependency("users_admin"))],
)
def revoke_user_session(
    session_id: str,
    principal: Principal = Depends(require_permission(Permission.USERS_MANAGE)),
    db: Session = Depends(get_db),
):
    """Immediately revoke an issued session or API token."""
    sess = db.execute(select(UserSession).where(UserSession.id == session_id)).scalar_one_or_none()
    if sess is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    sess.is_revoked = True
    append_audit_event(
        db,
        event_type="USER_SESSION_REVOKED",
        entity_type="user_session",
        entity_id=sess.id,
        actor=principal.username,
        payload={"target_user_id": sess.user_id},
    )
    db.commit()
