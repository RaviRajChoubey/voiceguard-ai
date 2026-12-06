"""Security helpers for PII masking, password hashing, session/token verification, and RBAC dependencies."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Callable, Optional

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.rbac import ALL_PERMISSIONS, Permission, Principal, Role, permissions_for_role
from app.database.base import utc_now
from app.database.session import get_db

SESSION_COOKIE_NAME = "voiceguard_session"
_SESSION_CONTEXT = "voiceguard-session-v2"
SESSION_TTL_SECONDS = 8 * 3600
PBKDF2_ITERATIONS = 210_000

_EXPORT_PII_PATTERNS = [
    (re.compile(r"\b(?!000|666|9\d{2})\d{3}[- ](?!00)\d{2}[- ](?!0000)\d{4}\b"), "***-**-****"),
    (re.compile(r"\b(?:\d[ -]*?){13,19}\b"), "****-****-****-XXXX"),
    (re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "*****0000*"),
    (re.compile(r"(?i)(?:aadhaar|aadhar|uid)\s*(?:number|no\.?|is|:)?\s*\d{4}[ -]?\d{4}[ -]?\d{4}\b"), "[MASKED-AADHAAR]"),
    (re.compile(r"(?i)\b(?:cvv|cvc|security code|pin)\s*(?:is|:|=)?\s*\d{3,4}\b"), "[MASKED-CVV]"),
    (re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"), "[MASKED-EMAIL]"),
]


def mask_pii_for_export(text: str) -> str:
    """Mask sensitive PII patterns before CSV/report export."""
    masked = text or ""
    for pattern, repl in _EXPORT_PII_PATTERNS:
        masked = pattern.sub(repl, masked)
    return masked


def mask_customer_identifier(customer_id: str) -> str:
    """Keep customer identifier pseudonymous and never export raw email/phone/SSN if supplied."""
    cleaned = mask_pii_for_export((customer_id or "").strip())
    if len(cleaned) > 6 and not cleaned.startswith("cust-"):
        return f"cust-{sha256_hex(cleaned)[:8]}"
    return cleaned


def canonical_json(data: Any) -> str:
    """Serialize data deterministically for cryptographic audit hash chaining."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def sha256_hex(payload: str) -> str:
    """Return lowercase SHA-256 hex digest of UTF-8 payload."""
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt_hex = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt_hex),
        PBKDF2_ITERATIONS,
    ).hex()
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt_hex}${dk}"


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash in constant time."""
    if not password or not encoded_hash:
        return False
    parts = encoded_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected_hex = parts[3]
    except ValueError:
        return False
    if iterations < 10_000:
        return False
    computed_hex = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()
    return hmac.compare_digest(computed_hex, expected_hex)


def build_session_cookie_value(api_token: str, *, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    """Build an HMAC-SHA256 signed bootstrap session cookie with explicit expiration."""
    exp_ts = int(time.time()) + ttl_seconds
    sig = hmac.new(
        api_token.encode("utf-8"),
        f"{_SESSION_CONTEXT}:{exp_ts}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{exp_ts}.{sig}"


def is_valid_api_token(candidate: Optional[str]) -> bool:
    """Constant-time validation of a candidate API token against configured API_ACCESS_TOKEN."""
    settings = get_settings()
    expected = settings.api_access_token.strip()
    if not expected or not candidate:
        return False
    return hmac.compare_digest(candidate.strip(), expected)


def is_valid_session_cookie(cookie_value: Optional[str]) -> bool:
    """Constant-time validation of the signed bootstrap HttpOnly session cookie including expiry."""
    settings = get_settings()
    expected_token = settings.api_access_token.strip()
    if not expected_token or not cookie_value or "." not in cookie_value:
        return False
    exp_raw, _, sig = cookie_value.partition(".")
    try:
        exp_ts = int(exp_raw)
    except ValueError:
        return False
    if exp_ts <= int(time.time()):
        return False
    expected_sig = hmac.new(
        expected_token.encode("utf-8"),
        f"{_SESSION_CONTEXT}:{exp_ts}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(sig, expected_sig)


def extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def lookup_db_session_principal(db: Session, raw_token: Optional[str], *, auth_method: str) -> Optional[Principal]:
    """Validate an opaque DB session/user API token against non-revoked, unexpired active users."""
    if not raw_token:
        return None
    from app.models.auth import UserAccount, UserSession

    token_hash = sha256_hex(raw_token.strip())
    row = db.execute(
        select(UserSession, UserAccount)
        .join(UserAccount, UserSession.user_id == UserAccount.id)
        .where(UserSession.token_hash == token_hash)
    ).first()
    if row is None:
        return None

    user_session, user = row
    now = utc_now()
    if user_session.is_revoked:
        return None
    if _as_utc(user_session.expires_at) <= _as_utc(now):
        return None
    if not user.is_active:
        return None

    try:
        role = Role(user.role)
    except ValueError:
        return None

    return Principal(
        user_id=user.id,
        username=user.username,
        full_name=user.full_name,
        role=role,
        permissions=permissions_for_role(role),
        auth_method=auth_method,
        session_id=user_session.id,
        is_bootstrap_token=False,
    )


def try_resolve_authenticated_principal(
    db: Session,
    *,
    authorization: Optional[str],
    cookie_value: Optional[str],
) -> Optional[Principal]:
    """Attempt to authenticate caller from Bearer token or HttpOnly session cookie."""
    bearer_token = extract_bearer_token(authorization)
    if bearer_token:
        if is_valid_api_token(bearer_token):
            return Principal(
                user_id="system-admin",
                username="bootstrap-admin",
                full_name="Initial Administrator",
                role=Role.ADMIN,
                permissions=ALL_PERMISSIONS,
                auth_method="bootstrap_bearer",
                session_id=None,
                is_bootstrap_token=True,
            )
        db_principal = lookup_db_session_principal(db, bearer_token, auth_method="user_bearer")
        if db_principal is not None:
            return db_principal

    if cookie_value:
        if is_valid_session_cookie(cookie_value):
            return Principal(
                user_id="system-admin",
                username="bootstrap-admin",
                full_name="Initial Administrator",
                role=Role.ADMIN,
                permissions=ALL_PERMISSIONS,
                auth_method="bootstrap_cookie",
                session_id=None,
                is_bootstrap_token=True,
            )
        db_principal = lookup_db_session_principal(db, cookie_value, auth_method="user_cookie")
        if db_principal is not None:
            return db_principal

    return None


def get_current_principal(
    authorization: Optional[str] = Header(default=None),
    voiceguard_session: Optional[str] = Cookie(default=None),
    db: Session = Depends(get_db),
) -> Principal:
    """Resolve authenticated caller principal or raise HTTP 401 when auth is required."""
    settings = get_settings()
    if not settings.is_auth_required:
        return Principal(
            user_id="local-dev-admin",
            username="local-dev",
            full_name="Local Dev Operator",
            role=Role.ADMIN,
            permissions=ALL_PERMISSIONS,
            auth_method="dev_auth_disabled",
            session_id=None,
            is_bootstrap_token=True,
        )

    principal = try_resolve_authenticated_principal(
        db,
        authorization=authorization,
        cookie_value=voiceguard_session,
    )
    if principal is not None:
        return principal

    if not settings.api_access_token:
        # Check whether any active user accounts exist before giving diagnostic detail
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required, but API_ACCESS_TOKEN is not configured.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def verify_optional_api_token(
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    """Backward-compatible authentication dependency returning the verified Principal."""
    return principal


def require_permission(permission: Permission) -> Callable[[Principal], Principal]:
    """Enforce deny-by-default RBAC authorization for the requested Permission."""

    def _dependency(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.has_permission(permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Forbidden: role '{principal.role.value}' lacks '{permission.value}' permission.",
            )
        return principal

    return _dependency


def issue_user_session(
    db: Session,
    *,
    user_id: str,
    token_type: str = "session",
    label: Optional[str] = None,
    ttl_seconds: int = SESSION_TTL_SECONDS,
) -> tuple[str, Any]:
    """Create a hashed, expirable UserSession record and return (raw_token, UserSession)."""
    from app.models.auth import UserSession

    raw_token = secrets.token_urlsafe(32)
    session_row = UserSession(
        user_id=user_id,
        token_hash=sha256_hex(raw_token),
        token_type=token_type,
        label=label,
        is_revoked=False,
        expires_at=utc_now() + timedelta(seconds=ttl_seconds),
    )
    db.add(session_row)
    db.flush()
    return raw_token, session_row
