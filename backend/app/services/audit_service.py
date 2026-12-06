"""Tamper-evident append-only audit log service with SHA-256 hash chaining."""

from contextlib import nullcontext
from datetime import datetime, timezone
import threading
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import canonical_json, sha256_hex
from app.database.base import utc_now
from app.models.audit import AuditLog

def _canonical_timestamp(dt: datetime) -> str:
    """Normalize timezone-aware datetimes to UTC before ISO serialization for Postgres/SQLite parity."""
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
    return dt.isoformat()


GENESIS_HASH = "0" * 64
_AUDIT_WRITE_LOCK = threading.Lock()
_PG_AUDIT_LOCK_ID = 84729109


def compute_audit_hash(
    *,
    sequence_num: int,
    previous_hash: str,
    event_type: str,
    entity_type: str,
    entity_id: str,
    actor: str,
    payload: Dict[str, Any],
    created_at_iso: str,
) -> str:
    """Compute deterministic SHA-256 hash linking this event to the prior audit record."""
    material = "|".join(
        [
            str(sequence_num),
            previous_hash,
            event_type,
            entity_type,
            entity_id,
            actor,
            canonical_json(payload),
            created_at_iso,
        ]
    )
    return sha256_hex(material)


def append_audit_event(
    db: Session,
    *,
    event_type: str,
    entity_type: str,
    entity_id: str,
    actor: str,
    payload: Dict[str, Any],
    call_id: Optional[str] = None,
) -> AuditLog:
    """
    Append an immutable audit log entry chained to the latest hash.

    On PostgreSQL, acquires a transaction-scoped advisory lock (`pg_advisory_xact_lock`)
    plus row lock so multi-process and multi-thread writers serialize safely without
    holding a global Python mutex. On SQLite, serializes with an in-process mutex.
    """
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    lock_ctx = nullcontext() if dialect == "postgresql" else _AUDIT_WRITE_LOCK

    with lock_ctx:
        if dialect == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": _PG_AUDIT_LOCK_ID})

        for attempt in range(16):
            # PostgreSQL serializes concurrent writers via pg_advisory_xact_lock above,
            # so a plain SELECT suffices and preserves least-privilege runtime roles that lack UPDATE.
            stmt = select(AuditLog).order_by(AuditLog.sequence_num.desc()).limit(1)
            latest = db.execute(stmt).scalar_one_or_none()
            next_seq = (latest.sequence_num + 1) if latest else 1
            prev_hash = latest.record_hash if latest else GENESIS_HASH
            created_at = utc_now()
            created_iso = _canonical_timestamp(created_at)

            record_hash = compute_audit_hash(
                sequence_num=next_seq,
                previous_hash=prev_hash,
                event_type=event_type,
                entity_type=entity_type,
                entity_id=entity_id,
                actor=actor,
                payload=payload,
                created_at_iso=created_iso,
            )

            entry = AuditLog(
                sequence_num=next_seq,
                event_type=event_type,
                entity_type=entity_type,
                entity_id=entity_id,
                call_id=call_id,
                actor=actor,
                payload_json=payload,
                previous_hash=prev_hash,
                record_hash=record_hash,
                created_at=created_at,
            )
            try:
                with db.begin_nested():
                    db.add(entry)
                    db.flush()
                return entry
            except IntegrityError:
                if attempt == 15:
                    raise
                continue

    raise RuntimeError("Failed to append audit event after retries")


def verify_audit_chain(db: Session) -> Dict[str, Any]:
    """Walk the entire audit log chronologically and verify cryptographic hash integrity."""
    # Query explicit column tuples (never cached ORM instances) for speed and immunity to stale identity maps.
    events = (
        db.execute(
            select(
                AuditLog.id,
                AuditLog.sequence_num,
                AuditLog.previous_hash,
                AuditLog.event_type,
                AuditLog.entity_type,
                AuditLog.entity_id,
                AuditLog.actor,
                AuditLog.payload_json,
                AuditLog.created_at,
                AuditLog.record_hash,
            ).order_by(AuditLog.sequence_num.asc())
        )
        .all()
    )
    total = len(events)
    broken_links: List[Dict[str, Any]] = []
    expected_prev = GENESIS_HASH
    expected_seq = 1

    for ev_id, seq_num, prev_hash, ev_type, ent_type, ent_id, actor, payload_json, created_at, rec_hash in events:
        if seq_num != expected_seq:
            broken_links.append(
                {
                    "sequence_num": seq_num,
                    "expected_sequence_num": expected_seq,
                    "reason": "Sequence gap or out-of-order audit entry",
                }
            )
        if prev_hash != expected_prev:
            broken_links.append(
                {
                    "sequence_num": seq_num,
                    "event_id": ev_id,
                    "reason": "previous_hash mismatch against preceding record_hash",
                }
            )

        created_iso = _canonical_timestamp(created_at)
        recomputed = compute_audit_hash(
            sequence_num=seq_num,
            previous_hash=prev_hash,
            event_type=ev_type,
            entity_type=ent_type,
            entity_id=ent_id,
            actor=actor,
            payload=payload_json or {},
            created_at_iso=created_iso,
        )
        if recomputed != rec_hash:
            broken_links.append(
                {
                    "sequence_num": seq_num,
                    "event_id": ev_id,
                    "reason": "record_hash verification failed (payload or metadata modified)",
                }
            )

        expected_prev = rec_hash
        expected_seq = seq_num + 1

    latest_hash = events[-1][9] if events else None
    first_invalid_seq = None
    if broken_links:
        seq_candidates = [
            b.get("sequence_num")
            for b in broken_links
            if isinstance(b.get("sequence_num"), int)
        ]
        first_invalid_seq = min(seq_candidates) if seq_candidates else None

    return {
        "verified": len(broken_links) == 0,
        "total_events": total,
        "checked_events": total,
        "first_invalid_sequence_num": first_invalid_seq,
        "verified_at": utc_now(),
        "broken_links": broken_links,
        "latest_hash": latest_hash,
    }


def count_call_audit_events(db: Session, call_id: str, event_type: Optional[str] = None) -> int:
    """Count audit entries for a given call_id (used by invariant verification)."""
    stmt = select(func.count(AuditLog.id)).where(AuditLog.call_id == call_id)
    if event_type:
        stmt = stmt.where(AuditLog.event_type == event_type)
    return int(db.execute(stmt).scalar_one() or 0)
