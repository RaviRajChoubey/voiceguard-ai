"""Centralized Role-Based Access Control (RBAC) roles, permissions, and enforcement dependencies."""

from dataclasses import dataclass
from enum import Enum
from typing import Dict, FrozenSet


class Role(str, Enum):
    ADMIN = "ADMIN"
    REVIEWER = "REVIEWER"
    ANALYST = "ANALYST"
    AUDITOR = "AUDITOR"


class Permission(str, Enum):
    AUTH_ME = "auth:me"
    USERS_MANAGE = "users:manage"
    CALLS_READ = "calls:read"
    CALLS_INGEST = "calls:ingest"
    CALLS_RETRY = "calls:retry"
    VIOLATIONS_READ = "violations:read"
    REVIEWS_READ = "reviews:read"
    REVIEWS_WRITE = "reviews:write"
    ESCALATIONS_RESOLVE = "escalations:resolve"
    ESCALATIONS_ASSIGN = "escalations:assign"
    POLICIES_READ = "policies:read"
    POLICIES_WRITE = "policies:write"
    AUDIT_READ = "audit:read"
    AUDIT_VERIFY = "audit:verify"
    ANALYTICS_READ = "analytics:read"
    SYSTEM_READ = "system:read"
    REPORTS_READ = "reports:read"
    REPORTS_EXPORT = "reports:export"


ALL_PERMISSIONS: FrozenSet[Permission] = frozenset(Permission)

# Deny-by-default least-privilege permission matrix.
ROLE_PERMISSIONS: Dict[Role, FrozenSet[Permission]] = {
    Role.ADMIN: ALL_PERMISSIONS,
    Role.REVIEWER: frozenset(
        {
            Permission.AUTH_ME,
            Permission.ANALYTICS_READ,
            Permission.CALLS_READ,
            Permission.VIOLATIONS_READ,
            Permission.REVIEWS_READ,
            Permission.REVIEWS_WRITE,
            Permission.ESCALATIONS_RESOLVE,
            Permission.POLICIES_READ,
        }
    ),
    Role.ANALYST: frozenset(
        {
            Permission.AUTH_ME,
            Permission.ANALYTICS_READ,
            Permission.CALLS_READ,
            Permission.VIOLATIONS_READ,
            Permission.POLICIES_READ,
            Permission.SYSTEM_READ,
            Permission.REPORTS_READ,
            Permission.REPORTS_EXPORT,
        }
    ),
    Role.AUDITOR: frozenset(
        {
            Permission.AUTH_ME,
            Permission.AUDIT_READ,
            Permission.AUDIT_VERIFY,
            Permission.REPORTS_READ,
            Permission.REPORTS_EXPORT,
        }
    ),
}


def permissions_for_role(role: Role) -> FrozenSet[Permission]:
    """Return immutable permission set granted to a role (deny-by-default for unknown roles)."""
    return ROLE_PERMISSIONS.get(role, frozenset())


@dataclass(frozen=True)
class Principal:
    """Verified authenticated caller identity and immutable authorization context."""

    user_id: str
    username: str
    full_name: str
    role: Role
    permissions: FrozenSet[Permission]
    auth_method: str
    session_id: str | None = None
    is_bootstrap_token: bool = False

    def has_permission(self, permission: Permission) -> bool:
        return permission in self.permissions

    @property
    def permission_names(self) -> list[str]:
        return sorted(p.value for p in self.permissions)
