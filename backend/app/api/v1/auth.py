"""Authentication status, username/password login, session cookies, and RBAC identity endpoints."""

from typing import List, Optional

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.rate_limit import (
    check_auth_lockout,
    clear_auth_failures,
    client_identifier_from_request,
    rate_limit_dependency,
    record_auth_failure,
)
from app.core.rbac import Principal, Role
from app.core.security import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    build_session_cookie_value,
    get_current_principal,
    is_valid_api_token,
    issue_user_session,
    lookup_db_session_principal,
    sha256_hex,
    try_resolve_authenticated_principal,
    verify_password,
)
from app.database.session import get_db
from app.models.auth import UserAccount, UserSession
from app.services.audit_service import append_audit_event

router = APIRouter(prefix="/auth", tags=["Authentication"])


class AuthStatusResponse(BaseModel):
    auth_required: bool
    authenticated: bool
    token_configured: bool


class AuthMeResponse(BaseModel):
    auth_required: bool
    authenticated: bool
    user_id: str
    username: str
    full_name: str
    role: Role
    permissions: List[str]


class SessionLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(..., min_length=1, max_length=512)


class CredentialsLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


def _set_session_cookie(response: Response, request: Request, value: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=value,
        httponly=True,
        samesite="lax",
        secure=(settings.is_production and request.url.scheme == "https"),
        path="/",
        max_age=SESSION_TTL_SECONDS,
    )


@router.get(
    "/status",
    response_model=AuthStatusResponse,
    dependencies=[Depends(rate_limit_dependency("auth_status"))],
)
def get_auth_status(
    authorization: Optional[str] = Header(default=None),
    voiceguard_session: Optional[str] = Cookie(default=None),
    db: Session = Depends(get_db),
) -> AuthStatusResponse:
    """Report whether authentication is required and if the current caller holds valid credentials."""
    settings = get_settings()
    if not settings.is_auth_required:
        return AuthStatusResponse(
            auth_required=False,
            authenticated=True,
            token_configured=bool(settings.api_access_token),
        )

    principal = try_resolve_authenticated_principal(
        db,
        authorization=authorization,
        cookie_value=voiceguard_session,
    )
    return AuthStatusResponse(
        auth_required=True,
        authenticated=principal is not None,
        token_configured=bool(settings.api_access_token),
    )


@router.get("/me", response_model=AuthMeResponse)
def get_current_identity(
    principal: Principal = Depends(get_current_principal),
) -> AuthMeResponse:
    """Return verified caller identity, assigned RBAC role, and granted permission list."""
    settings = get_settings()
    return AuthMeResponse(
        auth_required=settings.is_auth_required,
        authenticated=True,
        user_id=principal.user_id,
        username=principal.username,
        full_name=principal.full_name,
        role=principal.role,
        permissions=principal.permission_names,
    )


@router.post(
    "/session",
    response_model=AuthStatusResponse,
    dependencies=[Depends(rate_limit_dependency("auth_session"))],
)
def create_session(
    payload: SessionLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthStatusResponse:
    """Validate API_ACCESS_TOKEN or scoped user API token and issue an HttpOnly session cookie."""
    settings = get_settings()
    if not settings.is_auth_required:
        return AuthStatusResponse(
            auth_required=False,
            authenticated=True,
            token_configured=bool(settings.api_access_token),
        )

    client_key = f"token:{client_identifier_from_request(request)}"
    check_auth_lockout(client_key)

    candidate = payload.token.strip()
    if is_valid_api_token(candidate):
        clear_auth_failures(client_key)
        cookie_value = build_session_cookie_value(settings.api_access_token)
        _set_session_cookie(response, request, cookie_value)
        return AuthStatusResponse(
            auth_required=True,
            authenticated=True,
            token_configured=True,
        )

    user_principal = lookup_db_session_principal(db, candidate, auth_method="user_token_login")
    if user_principal is not None:
        clear_auth_failures(client_key)
        raw_session, _ = issue_user_session(db, user_id=user_principal.user_id, token_type="session")
        db.commit()
        _set_session_cookie(response, request, raw_session)
        return AuthStatusResponse(
            auth_required=True,
            authenticated=True,
            token_configured=bool(settings.api_access_token),
        )

    record_auth_failure(client_key)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API access token",
    )


@router.post(
    "/login",
    response_model=AuthMeResponse,
    dependencies=[Depends(rate_limit_dependency("auth_login"))],
)
def login_with_credentials(
    payload: CredentialsLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthMeResponse:
    """Authenticate an active DB user with username/password and set a revocable HttpOnly session cookie."""
    settings = get_settings()
    username = payload.username.strip()
    lock_key = f"login:{client_identifier_from_request(request)}:{username.lower()}"
    check_auth_lockout(lock_key)

    user = db.execute(select(UserAccount).where(UserAccount.username == username)).scalar_one_or_none()
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        record_auth_failure(lock_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    clear_auth_failures(lock_key)
    raw_session, sess = issue_user_session(db, user_id=user.id, token_type="session", label="browser-login")
    append_audit_event(
        db,
        event_type="USER_LOGIN_SUCCEEDED",
        entity_type="user_session",
        entity_id=sess.id,
        actor=user.username,
        payload={"role": user.role},
    )
    db.commit()
    _set_session_cookie(response, request, raw_session)

    role = Role(user.role)
    from app.core.rbac import permissions_for_role

    return AuthMeResponse(
        auth_required=settings.is_auth_required,
        authenticated=True,
        user_id=user.id,
        username=user.username,
        full_name=user.full_name,
        role=role,
        permissions=sorted(p.value for p in permissions_for_role(role)),
    )


@router.delete("/session", response_model=AuthStatusResponse)
def clear_session(
    response: Response,
    voiceguard_session: Optional[str] = Cookie(default=None),
    db: Session = Depends(get_db),
) -> AuthStatusResponse:
    """Revoke any active database session and clear the HttpOnly session cookie."""
    settings = get_settings()
    if voiceguard_session:
        token_hash = sha256_hex(voiceguard_session.strip())
        sess = db.execute(select(UserSession).where(UserSession.token_hash == token_hash)).scalar_one_or_none()
        if sess is not None and not sess.is_revoked:
            sess.is_revoked = True
            db.commit()
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return AuthStatusResponse(
        auth_required=settings.is_auth_required,
        authenticated=not settings.is_auth_required,
        token_configured=bool(settings.api_access_token),
    )
