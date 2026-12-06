"""Aggregated v1 API router."""

from fastapi import APIRouter

from app.api.v1 import (
    analytics,
    audit,
    auth,
    calls,
    policies,
    reports,
    reviews,
    system,
    users,
    violations,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(calls.router)
api_router.include_router(violations.router)
api_router.include_router(reviews.router)
api_router.include_router(policies.router)
api_router.include_router(audit.router)
api_router.include_router(analytics.router)
api_router.include_router(reports.router)
api_router.include_router(system.router)
