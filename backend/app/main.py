"""FastAPI application entrypoint for VoiceGuard AI."""

from collections import deque
from contextlib import asynccontextmanager
import threading
import time
from typing import List

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.rate_limit import close_rate_limiter
from app.core.rbac import ALL_PERMISSIONS, Permission, Principal, Role
from app.core.security import SESSION_COOKIE_NAME, try_resolve_authenticated_principal
from app.database.init_db import init_database
import app.database.session as session_mod
from app.services.policy_service import record_rejected_policy_attempt

settings = get_settings()
configure_logging(settings.log_level)
logger = get_logger(__name__)

_API_LATENCY_LOCK = threading.Lock()
_API_LATENCIES_MS: deque[float] = deque(maxlen=1000)


def get_live_api_latencies_ms() -> List[float]:
    """Return a snapshot of recent measured live HTTP API request latencies in ms."""
    with _API_LATENCY_LOCK:
        return list(_API_LATENCIES_MS)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize schema and demo seed data cleanly on startup."""
    logger.info("Starting VoiceGuard AI backend (%s)", settings.environment)
    init_database(seed_demo=True)
    yield
    close_rate_limiter()
    logger.info("Shutting down VoiceGuard AI backend")


app = FastAPI(
    title="VoiceGuard AI — Autonomous Voice Agent Safety & Invariant Verification",
    version=settings.app_version,
    description=(
        "Enterprise platform for continuous policy auditing, deterministic invariant verification, "
        "risk scoring, human review escalation, and tamper-evident audit compliance."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Requested-With"],
)


@app.middleware("http")
async def record_api_latency_middleware(request: Request, call_next):
    """Measure live HTTP API response latency and attach standard RateLimit headers."""
    start = time.perf_counter()
    response = await call_next(request)
    rl_headers = getattr(request.state, "rate_limit_headers", None)
    if isinstance(rl_headers, dict):
        for header_name, header_val in rl_headers.items():
            response.headers.setdefault(header_name, header_val)
    if request.url.path.startswith("/api/"):
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        with _API_LATENCY_LOCK:
            _API_LATENCIES_MS.append(elapsed_ms)
    return response


app.include_router(api_router)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Enforce auth/RBAC before auditing rejected policy updates and returning HTTP 422."""
    path = request.url.path
    runtime_settings = get_settings()

    principal: Principal | None = None
    if runtime_settings.is_auth_required:
        with session_mod.SessionLocal() as auth_db:
            principal = try_resolve_authenticated_principal(
                auth_db,
                authorization=request.headers.get("authorization"),
                cookie_value=request.cookies.get(SESSION_COOKIE_NAME),
            )
        if principal is None:
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Invalid or missing authentication credentials"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        if path.startswith("/api/v1/policies") and not principal.has_permission(Permission.POLICIES_WRITE):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Forbidden: lacks 'policies:write' permission."},
            )
        if path.startswith("/api/v1/calls") and not principal.has_permission(Permission.CALLS_INGEST):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Forbidden: lacks 'calls:ingest' permission."},
            )
        if path.startswith("/api/v1/users") and not principal.has_permission(Permission.USERS_MANAGE):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Forbidden: lacks 'users:manage' permission."},
            )
    else:
        principal = Principal(
            user_id="local-dev-admin",
            username="local-dev",
            full_name="Local Dev Operator",
            role=Role.ADMIN,
            permissions=ALL_PERMISSIONS,
            auth_method="dev_auth_disabled",
        )

    errors = exc.errors()
    is_policy_route = path.startswith("/api/v1/policies")
    is_call_policy_error = path.startswith("/api/v1/calls") and any(
        "policy_config" in str(err.get("loc", ""))
        or "enabled_invariants" in str(err.get("loc", ""))
        or "mandatory" in str(err.get("msg", "")).lower()
        or "invariant" in str(err.get("msg", "")).lower()
        for err in errors
    )

    if is_policy_route or is_call_policy_error:
        event_type = "POLICY_CHANGE_REJECTED" if is_policy_route else "POLICY_OVERRIDE_REJECTED"
        summary_msgs = [str(err.get("msg", ""))[:200] for err in errors[:5]]
        try:
            with session_mod.SessionLocal() as db:
                record_rejected_policy_attempt(
                    db,
                    event_type=event_type,
                    actor=principal.username if principal else "api-caller",
                    reason="; ".join(summary_msgs) or "Policy configuration validation failed",
                    entity_id=path,
                    details={"path": path, "errors": summary_msgs},
                )
                db.commit()
        except Exception as audit_exc:
            logger.warning("Failed to record rejected policy audit event (%s)", type(audit_exc).__name__)

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": jsonable_encoder(errors)},
    )


@app.get("/health", tags=["Health"])
def healthcheck():
    """Liveness and database connectivity readiness endpoint."""
    try:
        with session_mod.SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error("Healthcheck database probe failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database readiness check failed",
        )
    return {
        "status": "ok",
        "database": "connected",
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
    }
