"""Idempotent call ingestion service for single REST, bulk JSON, and CSV uploads."""

import csv
import io
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import canonical_json, sha256_hex
from app.database.base import utc_now
from app.models.audit import ProcessingError
from app.models.call import CallRecord, IngestionBatch
from app.schemas.call import CallIngestRequest, CallIngestResponse
from app.services.analysis_service import analyze_call_record
from app.services.audit_service import append_audit_event
from app.services.policy_service import get_or_create_active_policy
from app.utils.transcript import parse_transcript, turns_to_json


def _dispatch_analysis(db: Session, call_record: CallRecord, dispatch_async: bool) -> Optional[str]:
    from app.core.config import get_settings
    from app.workers.tasks import analyze_call_task

    settings = get_settings()
    if dispatch_async and not settings.celery_task_always_eager:
        task_id = call_record.celery_task_id or str(uuid.uuid4())
        if call_record.processing_status != "QUEUED" or call_record.celery_task_id != task_id:
            call_record.processing_status = "QUEUED"
            call_record.celery_task_id = task_id
            db.commit()
        analyze_call_task.apply_async((call_record.id, True), task_id=task_id)
        return task_id

    # Eager / inline transactional execution
    analyze_call_record(db, call_record.id, enable_llm=True, actor="voiceguard-ingestion")
    db.commit()
    return None


def ingest_single_call(
    db: Session,
    req: CallIngestRequest,
    *,
    dispatch_async: bool = True,
    batch_id: Optional[str] = None,
    actor: str = "ingestion-api",
    active_policy_id: Optional[int] = None,
    active_policy_version: Optional[int] = None,
) -> CallIngestResponse:
    """
    Ingest a voice-agent call idempotently.

    Duplicate submissions sharing `call_id` return the existing record without creating
    duplicate CallRecord rows or duplicate CALL_INGESTED audit entries (Invariant 7).
    """
    from app.core.config import get_settings
    from app.workers.tasks import analyze_call_task

    existing = db.execute(
        select(CallRecord).where(CallRecord.call_id == req.call_id)
    ).scalar_one_or_none()
    if existing is not None:
        return CallIngestResponse(
            call_id=existing.call_id,
            record_id=existing.id,
            status=existing.processing_status,
            duplicate=True,
            task_id=existing.celery_task_id,
            message="Duplicate call_id detected; returning idempotent existing record.",
        )

    turns, flattened_text, _warnings = parse_transcript(
        [t.model_dump() for t in req.transcript] if isinstance(req.transcript, list) else req.transcript
    )
    if active_policy_id is None or active_policy_version is None:
        active_policy = get_or_create_active_policy(db)
        active_policy_id = active_policy.id
        active_policy_version = active_policy.version_number

    idempotency_key = sha256_hex(
        canonical_json({"call_id": req.call_id, "agent_id": req.agent_id, "customer_id": req.customer_id})
    )

    use_async_queue = dispatch_async and not get_settings().celery_task_always_eager
    pre_task_id = str(uuid.uuid4()) if use_async_queue else None

    record = CallRecord(
        call_id=req.call_id,
        idempotency_key=idempotency_key,
        agent_id=req.agent_id,
        customer_id=req.customer_id,
        call_timestamp=req.timestamp if req.timestamp.tzinfo else req.timestamp.replace(tzinfo=timezone.utc),
        duration_seconds=req.call_duration,
        transcript_json=turns_to_json(turns),
        transcript_text=flattened_text,
        agent_metadata_json=req.agent_metadata or {},
        policy_config_override_json=(
            req.policy_config.model_dump(exclude_unset=True, exclude_none=True)
            if req.policy_config is not None
            else None
        ),
        policy_version_id=active_policy_id,
        batch_id=batch_id,
        processing_status="QUEUED" if use_async_queue else "INGESTED",
        celery_task_id=pre_task_id,
    )

    try:
        with db.begin_nested():
            db.add(record)
            db.flush()
            record_id = record.id
            append_audit_event(
                db,
                event_type="CALL_INGESTED",
                entity_type="call_record",
                entity_id=record_id,
                call_id=record.call_id,
                actor=actor,
                payload={
                    "agent_id": record.agent_id,
                    "duration_seconds": record.duration_seconds,
                    "policy_version": active_policy_version,
                    "batch_id": batch_id,
                },
            )
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_after_race = db.execute(
            select(CallRecord).where(CallRecord.call_id == req.call_id)
        ).scalar_one_or_none()
        if existing_after_race is not None:
            return CallIngestResponse(
                call_id=existing_after_race.call_id,
                record_id=existing_after_race.id,
                status=existing_after_race.processing_status,
                duplicate=True,
                task_id=existing_after_race.celery_task_id,
                message="Concurrent duplicate call_id resolved idempotently.",
            )
        raise

    if use_async_queue:
        try:
            analyze_call_task.apply_async((record_id, True), task_id=pre_task_id)
        except Exception as exc:
            db.rollback()
            failed_rec = db.get(CallRecord, record_id)
            if failed_rec is not None:
                failed_rec.processing_status = "FAILED"
            db.add(
                ProcessingError(
                    call_id=req.call_id,
                    stage="celery_dispatch",
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:1000],
                    retry_attempt=0,
                    resolved=False,
                )
            )
            db.commit()
            raise
        return CallIngestResponse(
            call_id=req.call_id,
            record_id=record_id,
            status="QUEUED",
            duplicate=False,
            task_id=pre_task_id,
            message="Call queued for async analysis.",
        )

    _dispatch_analysis(db, record, dispatch_async=False)
    db.refresh(record)
    return CallIngestResponse(
        call_id=record.call_id,
        record_id=record.id,
        status=record.processing_status,
        duplicate=False,
        task_id=None,
        message="Call ingested and processed successfully.",
    )


def ingest_bulk_calls(
    db: Session,
    raw_items: List[Dict[str, Any]],
    *,
    source_type: str = "api_bulk",
    filename: Optional[str] = None,
    dispatch_async: bool = True,
    actor: str = "bulk-ingestion-api",
) -> Tuple[IngestionBatch, List[Dict[str, Any]]]:
    """Validate and ingest a batch of call dictionaries, tracking accepted/duplicate/failed counts."""
    batch = IngestionBatch(
        source_type=source_type,
        filename=filename,
        total_records=len(raw_items),
        status="PROCESSING",
        created_by=actor,
    )
    db.add(batch)
    db.commit()
    batch_id = batch.id
    active_policy = get_or_create_active_policy(db)
    policy_id = active_policy.id
    policy_version = active_policy.version_number

    accepted = 0
    duplicates = 0
    failed = 0
    errors: List[Dict[str, Any]] = []

    for idx, item in enumerate(raw_items):
        try:
            req = CallIngestRequest.model_validate(item)
            res = ingest_single_call(
                db,
                req,
                dispatch_async=dispatch_async,
                batch_id=batch_id,
                actor=actor,
                active_policy_id=policy_id,
                active_policy_version=policy_version,
            )
            if res.duplicate:
                duplicates += 1
            else:
                accepted += 1
        except (ValidationError, Exception) as exc:
            db.rollback()
            failed += 1
            call_id_hint = str(item.get("call_id", f"row-{idx}")) if isinstance(item, dict) else f"row-{idx}"
            errors.append({"index": idx, "call_id": call_id_hint, "error": str(exc)})
            db.add(
                ProcessingError(
                    call_id=call_id_hint,
                    stage="bulk_ingestion",
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:1000],
                    retry_attempt=0,
                    resolved=False,
                )
            )
            db.commit()

    batch.accepted_records = accepted
    batch.duplicate_records = duplicates
    batch.failed_records = failed
    batch.status = "COMPLETED" if failed == 0 else "COMPLETED_WITH_ERRORS"
    batch.completed_at = utc_now()
    append_audit_event(
        db,
        event_type="BATCH_INGESTED",
        entity_type="ingestion_batch",
        entity_id=batch.id,
        actor=actor,
        payload={
            "source_type": source_type,
            "total": len(raw_items),
            "accepted": accepted,
            "duplicates": duplicates,
            "failed": failed,
        },
    )
    db.commit()
    return batch, errors


def parse_uploaded_csv(content: bytes) -> List[Dict[str, Any]]:
    """Parse CSV file bytes into normalized raw call payloads."""
    decoded = content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(decoded))
    rows: List[Dict[str, Any]] = []
    for row in reader:
        transcript_raw = row.get("transcript", "")
        parsed_transcript: Any = transcript_raw
        if isinstance(transcript_raw, str) and transcript_raw.strip().startswith("["):
            try:
                parsed_transcript = json.loads(transcript_raw)
            except json.JSONDecodeError:
                parsed_transcript = transcript_raw

        metadata_raw = row.get("agent_metadata") or "{}"
        try:
            metadata = json.loads(metadata_raw) if isinstance(metadata_raw, str) else {}
        except json.JSONDecodeError:
            metadata = {}

        policy_raw = row.get("policy_config")
        policy_cfg: Any = None
        if policy_raw not in (None, ""):
            try:
                policy_cfg = json.loads(policy_raw)
            except json.JSONDecodeError as exc:
                policy_cfg = f"__invalid_json__:{exc}"

        raw_dur = row.get("call_duration")
        try:
            call_duration = int(raw_dur) if raw_dur not in (None, "") else 0
        except (TypeError, ValueError):
            call_duration = -1  # triggers Pydantic >= 0 ValidationError per row rather than aborting batch

        rows.append(
            {
                "call_id": row.get("call_id", ""),
                "agent_id": row.get("agent_id", ""),
                "customer_id": row.get("customer_id", ""),
                "timestamp": row.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                "transcript": parsed_transcript,
                "call_duration": call_duration,
                "agent_metadata": metadata,
                "policy_config": policy_cfg,
            }
        )
    return rows


def parse_uploaded_json(content: bytes) -> List[Dict[str, Any]]:
    """Parse JSON or JSONL file bytes into list of raw call dicts."""
    text = content.decode("utf-8-sig").strip()
    if not text:
        return []
    if text.startswith("["):
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    if text.startswith("{"):
        parsed = json.loads(text)
        if isinstance(parsed, dict) and "calls" in parsed and isinstance(parsed["calls"], list):
            return parsed["calls"]
        return [parsed]
    # Fallback: JSON Lines (JSONL)
    items: List[Dict[str, Any]] = []
    for line in text.splitlines():
        if line.strip():
            items.append(json.loads(line))
    return items
