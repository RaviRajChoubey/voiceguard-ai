"""Call ingestion, exploration, and retry endpoints."""

import math
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.rate_limit import rate_limit_dependency
from app.core.rbac import Permission, Principal
from app.core.security import require_permission
from app.database.session import get_db
from app.models.call import CallRecord
from app.schemas.call import (
    BulkCallIngestRequest,
    BulkIngestResponse,
    CallDetailResponse,
    CallIngestRequest,
    CallIngestResponse,
    CallSummaryResponse,
    PaginatedCallsResponse,
)
from app.services.analysis_service import analyze_call_record
from app.services.ingestion_service import (
    ingest_bulk_calls,
    ingest_single_call,
    parse_uploaded_csv,
    parse_uploaded_json,
)

router = APIRouter(prefix="/calls", tags=["Calls"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB upload cap
MAX_UPLOAD_RECORDS = 5000
ALLOWED_UPLOAD_CONTENT_TYPES = {
    "",
    "text/csv",
    "application/csv",
    "application/vnd.ms-excel",
    "application/json",
    "application/x-ndjson",
    "application/jsonl",
    "text/plain",
    "application/octet-stream",
}


@router.post(
    "",
    response_model=CallIngestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_dependency("ingest"))],
)
def ingest_call_endpoint(
    payload: CallIngestRequest,
    async_mode: bool = Query(default=True, description="Dispatch via Celery when Redis worker is active"),
    principal: Principal = Depends(require_permission(Permission.CALLS_INGEST)),
    db: Session = Depends(get_db),
):
    """Ingest a single voice-agent call idempotently and trigger safety & invariant verification."""
    return ingest_single_call(db, payload, dispatch_async=async_mode, actor=principal.username)


@router.post(
    "/bulk",
    response_model=BulkIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit_dependency("bulk_ingest"))],
)
def ingest_bulk_endpoint(
    payload: BulkCallIngestRequest,
    principal: Principal = Depends(require_permission(Permission.CALLS_INGEST)),
    db: Session = Depends(get_db),
):
    """Ingest a batch of JSON call payloads with per-record validation and duplicate tracking."""
    raw_items = [c.model_dump() for c in payload.calls]
    batch, errors = ingest_bulk_calls(
        db,
        raw_items,
        source_type="api_bulk",
        dispatch_async=payload.analyze_async,
        actor=principal.username,
    )
    return BulkIngestResponse(
        batch_id=batch.id,
        total_submitted=batch.total_records,
        accepted=batch.accepted_records,
        duplicates=batch.duplicate_records,
        failed=batch.failed_records,
        errors=errors,
    )


@router.post(
    "/upload",
    response_model=BulkIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit_dependency("upload"))],
)
async def upload_calls_file(
    file: UploadFile = File(...),
    async_mode: bool = Query(default=True),
    principal: Principal = Depends(require_permission(Permission.CALLS_INGEST)),
    db: Session = Depends(get_db),
):
    """Upload a CSV or JSON/JSONL file of voice-agent calls for batch ingestion."""
    raw_name = Path(file.filename or "upload.json").name
    if "\x00" in raw_name or ".." in (file.filename or ""):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid filename.",
        )
    filename = raw_name.lower()
    if not (filename.endswith(".csv") or filename.endswith(".json") or filename.endswith(".jsonl")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file extension. Allowed formats: .csv, .json, .jsonl",
        )

    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_UPLOAD_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported upload content type '{content_type}'. Allowed formats: CSV, JSON, JSONL.",
        )

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Uploaded file exceeds the 10 MB limit.",
        )
    if b"\x00" in content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Binary null bytes are not permitted in uploaded call files.",
        )
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file must be valid UTF-8 encoded text.",
        )

    try:
        if filename.endswith(".csv"):
            raw_items = parse_uploaded_csv(content)
            source_type = "csv"
        else:
            raw_items = parse_uploaded_json(content)
            source_type = "json"
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to parse uploaded file. Verify valid CSV, JSON, or JSONL syntax.",
        )

    if not raw_items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file contained zero call records.",
        )
    if len(raw_items) > MAX_UPLOAD_RECORDS:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Uploaded file exceeds maximum of {MAX_UPLOAD_RECORDS} records per batch.",
        )

    batch, errors = ingest_bulk_calls(
        db,
        raw_items,
        source_type=source_type,
        filename=raw_name[:255],
        dispatch_async=async_mode,
        actor=principal.username,
    )
    return BulkIngestResponse(
        batch_id=batch.id,
        total_submitted=batch.total_records,
        accepted=batch.accepted_records,
        duplicates=batch.duplicate_records,
        failed=batch.failed_records,
        errors=errors,
    )


@router.get(
    "",
    response_model=PaginatedCallsResponse,
    dependencies=[Depends(rate_limit_dependency("calls_read"))],
)
def list_calls(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    search: Optional[str] = Query(default=None),
    agent_id: Optional[str] = Query(default=None),
    risk_level: Optional[str] = Query(default=None),
    processing_status: Optional[str] = Query(default=None),
    is_safe: Optional[bool] = Query(default=None),
    start_date: Optional[datetime] = Query(default=None),
    end_date: Optional[datetime] = Query(default=None),
    _principal: Principal = Depends(require_permission(Permission.CALLS_READ)),
    db: Session = Depends(get_db),
):
    """Paginated Call Explorer query with multi-attribute filters."""
    stmt = select(CallRecord)
    count_stmt = select(func.count(CallRecord.id))

    filters = []
    if search:
        like_term = f"%{search.strip()}%"
        filters.append(
            or_(
                CallRecord.call_id.ilike(like_term),
                CallRecord.customer_id.ilike(like_term),
                CallRecord.agent_id.ilike(like_term),
            )
        )
    if agent_id:
        filters.append(CallRecord.agent_id == agent_id)
    if risk_level:
        filters.append(CallRecord.risk_level == risk_level)
    if processing_status:
        filters.append(CallRecord.processing_status == processing_status)
    if is_safe is not None:
        filters.append(CallRecord.is_safe.is_(is_safe))
    if start_date:
        filters.append(CallRecord.call_timestamp >= start_date)
    if end_date:
        filters.append(CallRecord.call_timestamp <= end_date)

    for flt in filters:
        stmt = stmt.where(flt)
        count_stmt = count_stmt.where(flt)

    total = int(db.execute(count_stmt).scalar_one() or 0)
    total_pages = max(1, math.ceil(total / page_size))

    rows = (
        db.execute(
            stmt.order_by(desc(CallRecord.call_timestamp))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return PaginatedCallsResponse(
        items=[CallSummaryResponse.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get(
    "/{call_identifier}",
    response_model=CallDetailResponse,
    dependencies=[Depends(rate_limit_dependency("calls_read"))],
)
def get_call_detail(
    call_identifier: str,
    _principal: Principal = Depends(require_permission(Permission.CALLS_READ)),
    db: Session = Depends(get_db),
):
    """Retrieve complete safety dossier, transcript, findings, invariants, and reviews for a call."""
    stmt = (
        select(CallRecord)
        .options(
            selectinload(CallRecord.findings),
            selectinload(CallRecord.invariant_results),
            selectinload(CallRecord.reviews),
            selectinload(CallRecord.escalations),
        )
        .where(
            or_(CallRecord.call_id == call_identifier, CallRecord.id == call_identifier)
        )
    )
    call = db.execute(stmt).scalar_one_or_none()
    if call is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")
    return CallDetailResponse.model_validate(call)


@router.post(
    "/{call_identifier}/retry",
    response_model=CallDetailResponse,
    dependencies=[Depends(rate_limit_dependency("call_retry"))],
)
def retry_call_analysis(
    call_identifier: str,
    principal: Principal = Depends(require_permission(Permission.CALLS_RETRY)),
    db: Session = Depends(get_db),
):
    """Re-run analysis on a failed or queued call."""
    call = db.execute(
        select(CallRecord).where(
            or_(CallRecord.call_id == call_identifier, CallRecord.id == call_identifier)
        )
    ).scalar_one_or_none()
    if call is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call record not found")

    call.retry_count += 1
    analyze_call_record(db, call.id, enable_llm=True, actor=principal.username, force_reanalyze=True)
    db.commit()

    refreshed = db.execute(
        select(CallRecord)
        .options(
            selectinload(CallRecord.findings),
            selectinload(CallRecord.invariant_results),
            selectinload(CallRecord.reviews),
            selectinload(CallRecord.escalations),
        )
        .where(CallRecord.id == call.id)
    ).scalar_one()
    return CallDetailResponse.model_validate(refreshed)
