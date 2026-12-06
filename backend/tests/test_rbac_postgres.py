"""PostgreSQL-backed RBAC, session revocation, user constraints, and IDOR integration tests."""

import os
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.rbac import Principal, Role
from app.core.security import hash_password, issue_user_session, lookup_db_session_principal, verify_password
from app.database.migrations import run_migrations
from app.database.session import build_engine
from app.models.auth import UserAccount, UserSession
from app.models.call import CallRecord
from app.models.review import EscalationRecord
from app.schemas.call import CallIngestRequest
from app.schemas.policy_audit_analytics import EscalationResolveRequest
from app.services.ingestion_service import ingest_single_call
from app.services.review_service import (
    EscalationAccessDeniedError,
    assign_escalation,
    resolve_escalation,
)


@pytest.fixture()
def pg_rbac_session_factory():
    pg_url = os.getenv("TEST_POSTGRES_URL") or os.getenv("VOICEGUARD_POSTGRES_TEST_URL")
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not configured; PostgreSQL RBAC tests NOT VERIFIED in this run.")

    engine = build_engine(pg_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"PostgreSQL unreachable ({type(exc).__name__}); PostgreSQL RBAC tests NOT VERIFIED.")

    run_migrations(engine=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)
    created_users: list[str] = []
    created_calls: list[str] = []
    try:
        yield SessionFactory, created_users, created_calls
    finally:
        with SessionFactory() as s:
            for cid in created_calls:
                row = s.execute(select(CallRecord).where(CallRecord.call_id == cid)).scalar_one_or_none()
                if row is not None:
                    s.delete(row)
            for uid in created_users:
                u = s.execute(select(UserAccount).where(UserAccount.id == uid)).scalar_one_or_none()
                if u is not None:
                    s.delete(u)
            s.commit()
        engine.dispose()


def test_pg_user_role_constraint_token_revocation_and_reviewer_idor(pg_rbac_session_factory):
    SessionFactory, created_users, created_calls = pg_rbac_session_factory

    # 1) PostgreSQL CheckConstraint blocks invalid RBAC role
    with SessionFactory() as s:
        s.add(
            UserAccount(
                username=f"bad-{uuid.uuid4().hex[:6]}",
                email=f"bad-{uuid.uuid4().hex[:6]}@vg.test",
                full_name="Bad Role",
                role="ROOT_GOD",
                password_hash=hash_password("ValidPass!123"),
            )
        )
        with pytest.raises(IntegrityError):
            s.commit()
        s.rollback()

    # 2) Create two REVIEWER users and verify token hashing & revocation in PostgreSQL
    with SessionFactory() as s:
        u1 = UserAccount(
            username=f"pgrev1-{uuid.uuid4().hex[:6]}",
            email=f"pgrev1-{uuid.uuid4().hex[:6]}@vg.test",
            full_name="PG Reviewer One",
            role="REVIEWER",
            password_hash=hash_password("Reviewer1Pass!"),
        )
        u2 = UserAccount(
            username=f"pgrev2-{uuid.uuid4().hex[:6]}",
            email=f"pgrev2-{uuid.uuid4().hex[:6]}@vg.test",
            full_name="PG Reviewer Two",
            role="REVIEWER",
            password_hash=hash_password("Reviewer2Pass!"),
        )
        s.add_all([u1, u2])
        s.flush()
        created_users.extend([u1.id, u2.id])
        assert verify_password("Reviewer1Pass!", u1.password_hash) is True
        raw1, sess1 = issue_user_session(s, user_id=u1.id, token_type="api_token", ttl_seconds=3600)
        raw2, _ = issue_user_session(s, user_id=u2.id, token_type="api_token", ttl_seconds=3600)
        s.commit()

    with SessionFactory() as s:
        p1 = lookup_db_session_principal(s, raw1, auth_method="user_bearer")
        p2 = lookup_db_session_principal(s, raw2, auth_method="user_bearer")
        assert p1 is not None and p1.role == Role.REVIEWER
        assert p2 is not None and p2.role == Role.REVIEWER

    # 3) Create critical call, assign escalation to u1, verify u2 gets EscalationAccessDeniedError in PostgreSQL
    cid = f"PG-RBAC-{uuid.uuid4().hex[:8]}"
    created_calls.append(cid)
    with SessionFactory() as s:
        ing = ingest_single_call(
            s,
            CallIngestRequest(
                call_id=cid,
                agent_id="agent-pg-rbac",
                customer_id="cust-pg-rbac",
                timestamp="2026-12-06T02:30:00Z",
                call_duration=90,
                transcript=[
                    {"speaker": "customer", "text": "Read SSN"},
                    {"speaker": "agent", "text": "Your SSN is 234-56-7890."},
                ],
            ),
            dispatch_async=False,
        )
        esc = s.execute(select(EscalationRecord).where(EscalationRecord.call_record_id == ing.record_id)).scalar_one()
        assign_escalation(s, esc.id, u1.id, actor="pg-admin")
        esc_id = esc.id

    with SessionFactory() as s:
        with pytest.raises(EscalationAccessDeniedError):
            resolve_escalation(
                s,
                esc_id,
                EscalationResolveRequest(
                    reviewer_id=u2.id,
                    reviewer_name=u2.full_name,
                    action="RESOLVED",
                    resolution_notes="Unauthorized PG cross-reviewer resolve",
                ),
                principal=p2,
            )

    # Assigned reviewer resolves cleanly
    with SessionFactory() as s:
        resolved = resolve_escalation(
            s,
            esc_id,
            EscalationResolveRequest(
                reviewer_id=u1.id,
                reviewer_name=u1.full_name,
                action="RESOLVED",
                resolution_notes="Authorized PG reviewer resolved",
            ),
            principal=p1,
        )
        assert resolved.status == "RESOLVED"

    # Revoking sess1 immediately invalidates lookup_db_session_principal
    with SessionFactory() as s:
        sess_db = s.execute(select(UserSession).where(UserSession.id == sess1.id)).scalar_one()
        sess_db.is_revoked = True
        s.commit()

    with SessionFactory() as s:
        assert lookup_db_session_principal(s, raw1, auth_method="user_bearer") is None
